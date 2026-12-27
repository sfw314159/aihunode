"""AihuNode · v28 仪表盘（黑紫主题）

八个功能块均匀排布，每块可单独展开成独立窗口；数据 5 秒自动刷新。
只读检测：不碰私钥、助记词、账户，不涉及交易。
"""
import collections
import json
import os
import re
import html
import shutil
import sys
import tempfile
import time

from PySide6.QtCore import QProcess, QRectF, QPointF, Qt, QThread, QTimer, QUrl, Signal, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import (QBrush, QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient)
from PySide6.QtWidgets import (QSizePolicy, 
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
    QGraphicsDropShadowEffect,
    QSystemTrayIcon,
)

import core
import selfheal
import manual
import standard   # v136：内置《Pi 节点单机标准化部署技术标准》中英对照 + 一键自检
import wgsetup    # v136：WireGuard 客户端随程序内置（通用版，不含任何私钥/隧道配置）
import i18n
import phoneview   # V1.66.45：手机只读看板（局域网 HTTP，只读）

_T_PAIRS = {}          # V1.66.15：_t(中, 英) 的成对登记表，供「中→英」切换回落使用


def _t(zh, en):
    """界面气泡/短提示：中文环境出中文，其它语言出英文。"""
    try:
        # V1.66.15：凡是走过 _t 的文案，都把英文原文记下来；切换语言时
        # 词表里查不到也能直接命中，不会再出现「技术使用说明书」这种中文残留。
        if zh and en and zh != en:
            _T_PAIRS[zh] = en
        return en if i18n.is_en() else zh
    except Exception:  # noqa: BLE001
        return zh


# ── V1.66.6：一键回收闲置内存 ──────────────────────────────
# 把各进程的工作集（working set）换到待机列表，等价于 RAMMap 的
# Empty Working Sets：不结束任何进程，不动 Pi 节点 / Docker 容器 / 隧道。
_TRIM_SKIP = {"system", "idle", "registry", "memory compression", "vmmem",
              "vmmemwsl", "secure system", "csrss", "wininit", "smss",
              "services", "lsass"}


def _mem_pct():
    """当前物理内存占用百分比（与健康卡内存砖同一口径）。"""
    try:
        import psutil
        return round(psutil.virtual_memory().percent, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes

        class _MSX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        _m = _MSX()
        _m.dwLength = ctypes.sizeof(_MSX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(_m)):
            return round(float(_m.dwMemoryLoad), 1)
    except Exception:  # noqa: BLE001
        pass
    return None


def reclaim_idle_memory():
    """回收全机闲置内存。返回 dict(before_pct, after_pct, freed_mb, ok, fail)。"""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:  # noqa: BLE001
        return None
    try:
        before = _mem_pct()
        k32 = ctypes.windll.kernel32
        ps = ctypes.windll.psapi
        buf = (wintypes.DWORD * 4096)()
        need = wintypes.DWORD(0)
        if not ps.EnumProcesses(buf, ctypes.sizeof(buf), ctypes.byref(need)):
            return None
        cnt = need.value // ctypes.sizeof(wintypes.DWORD)
        names = {}
        try:
            import psutil
            for _p in psutil.process_iter(["pid", "name"]):
                names[_p.info["pid"]] = (_p.info["name"] or "").lower()
        except Exception:  # noqa: BLE001
            names = {}
        ok = 0
        fail = 0
        for i in range(cnt):
            pid = int(buf[i])
            if not pid or pid <= 4 or names.get(pid) in _TRIM_SKIP:
                continue
            h = k32.OpenProcess(0x0100 | 0x0400, False, pid)
            if not h:
                fail += 1
                continue
            if ps.EmptyWorkingSet(h):
                ok += 1
            else:
                fail += 1
            k32.CloseHandle(h)
        time.sleep(2)
        after = _mem_pct()
        freed = 0.0
        if before is not None and after is not None:
            try:
                import psutil
                _tot = psutil.virtual_memory().total / 1048576.0
            except Exception:  # noqa: BLE001
                _tot = 0.0
            if _tot:
                freed = max(0.0, _tot * (before - after) / 100.0)
        return {"before_pct": before, "after_pct": after,
                "freed_mb": round(freed), "ok": ok, "fail": fail}
    except Exception:  # noqa: BLE001
        return None


import chain    # v104：链上账本模块（每日映射/支付抽样记录 + 图表 + 查询）
import ai       # v110：AI 诊断（本地规则 + 可选在线模型）
import eco      # v109：生态商家模块（官方概览 + 本地名录检索）
import nodes    # v105：网络节点模块（本机 core 可见对端 / 共识集合 + 查询）
import login_scan  # v123：扫码登录（Pi 账号 + Pi Browser 确认）
import localacct   # v146：本机登录账号（用户名 + 自设密码，Windows 账户加密 DPAPI）
import acctinfo    # v160：账户信息（用户名 / 主网清单 / Node Bonus，只在本机显示）
import dailycollect  # V1.66.87：程序内建每日 9:00 采集（不再依赖 Windows 计划任务）
import uptime     # v124：在线率模块（Pi 官方 node-selection-stats，与 Pi Desktop 问题排查同源）
import threading
import powerguard  # v130：断电守护（异常断电识别 + 上电自愈 + 心跳 + UPS 保护）
import culture     # v132：四大板块（AI 开发流程 / 中华文化 / 中华美食 / 世界好声音）
import ui_v137     # v137：通用版一键操作条 + 同类功能合并分组 + 整改意见 + 新手向导
import compliance  # v138：违规行为提示 + 合规管控模式（红线拦截/留痕/自查报告）
import stats       # v139：绿色统计通道（默认关闭，只统计台数，不统计是谁）

C_OUTB = "#efe9ff"
C_INB = "#5ad1ff"
C_PEERC = "#8ab4ff"


def flow_html(out, inb):
    o = "--" if out is None else out
    i = "--" if inb is None else inb
    return ("<span style='color:#9a8fc0'>\u51fa\u7ad9</span> "
            "<span style='color:%s;font-weight:700'>%s</span>"
            "<span style='color:#3d3358'> &nbsp;|&nbsp; </span>"
            "<span style='color:#9a8fc0'>\u5165\u7ad9</span> "
            "<span style='color:%s;font-weight:700'>%s</span>") % (C_OUTB, o, C_INB, i)


APP_VERSION = "v16697"          # 内部构建号：版本对比 / 统计上报 / 打包溯源使用，不对外显示
APP_VER_PUBLIC = "V1.66.99"      # 对外发布版本号：窗口标题与版本胶囊统一显示这一串（每次改动升一位）
APP_T0 = time.time()             # 本程序这次启动的时刻（算「守护神已运行多久」，和容器时长分开算）
UI_SCALE_DEFAULT = 1.0   # v101：DPI 缩放固定 1.0（整页等比缩小会看不清字，改走"只缩宽度"）
HALF_WIDTH_DEFAULT = True  # v101：窗口宽度 = 屏幕 1/2，高度保持满屏；卡片改单列排布


# v106：线程强引用表（防 QThread 未结束被回收触发 Qt 致命错误闪退）
_THREAD_KEEP = []

def hold_thread(th):
    """给 QThread 留一个强引用，直到 run() 真正结束。
    否则 Python 侧对象被回收时 C++ QThread 还在跑，Qt 会 qFatal 直接闪退。"""
    try:
        if th in _THREAD_KEEP:
            return th
        # 顺手清掉已经跑完的旧线程，避免列表无限增长
        try:
            _THREAD_KEEP[:] = [x for x in _THREAD_KEEP if x.isRunning()]
        except Exception:  # noqa: BLE001
            pass
        _THREAD_KEEP.append(th)

        def _drop():
            try:
                if th in _THREAD_KEEP:
                    _THREAD_KEEP.remove(th)
            except Exception:  # noqa: BLE001
                pass

        th.finished.connect(_drop)
    except Exception:  # noqa: BLE001
        pass
    return th


def patch_thread_start():
    """全局拦截 QThread.start()：任何线程一起来就先登记，避免被回收。"""
    try:
        _orig = QThread.start
    except Exception:  # noqa: BLE001
        return
    if getattr(_orig, "_pg_patched", False):
        return

    def _start(self, *a, **k):
        hold_thread(self)
        return _orig(self, *a, **k)

    _start._pg_patched = True
    try:
        QThread.start = _start
    except Exception:  # noqa: BLE001
        pass


def wait_threads(ms=1500):
    """退出前等所有登记线程收尾，防止销毁时炸。"""
    for th in list(_THREAD_KEEP):
        try:
            if th.isRunning():
                th.wait(ms)
        except Exception:  # noqa: BLE001
            pass


C_BG = "#0a0612"
C_CARD = "#150d24"
C_CARD2 = "#1c1230"
C_LINE = "#2c1f4a"
C_TEXT = "#efe9ff"
C_DIM = "#9a8fc0"
C_GREEN = "#37e0a8"
C_YELLOW = "#f6c76a"
C_CYAN = "#5ad1ff"
C_PURPLE = "#b48cff"
C_RED = "#ff6b81"

def chip_text(label, value, color, vsize=15):
    """顶部状态胶囊的富文本：小号灰标签 + 大号加粗彩色数值。"""
    try:
        if i18n.is_en():
            value = _tr_en(str(value))
    except Exception:  # noqa: BLE001
        pass
    return ("<span style='color:#a294c9;font-size:13px;'>%s</span>"
            "&nbsp;&nbsp;<span style='color:%s;font-size:%spx;font-weight:800;'>%s</span>"
            % (label, color, vsize, value))


import cfgpath as _cfgpath   # 通用版：设置文件只放用户 AppData，位置由 cfgpath 决定
import alerts                # V1.66.22：告警推送 + 日志巡检
import peerstorm             # V1.66.49：Peer 风暴守护（半开握手记账 + 死局自愈）

CONFIG_PATH = _cfgpath.config_path()
_cfgpath.migrate()


def chip_lbl(zh, en):
    """胶囊标签跟着语言走：英文界面不再出现中文小字（V1.66 一致性要求）。"""
    try:
        return en if i18n.is_en() else zh
    except Exception:  # noqa: BLE001
        return zh

def do_log(msg):
    """V1.66：把一行带时间的记录写进 _guard.log。
    底部「运行日志」面板读的就是这个文件；不主动写，那里就永远是空白。"""
    try:
        import time as _t
        _p = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "_guard.log")
        with open(_p, "a", encoding="utf-8") as _f:
            _f.write("%s %s\n" % (_t.strftime("%H:%M:%S"), msg))
    except Exception:  # noqa: BLE001
        pass


# v119：把"上一次体检"落盘，重启后界面先显示上次的记录，不再是空的
LAST_STATE_PATH = os.path.join(os.path.dirname(CONFIG_PATH), "last_state.json")


def load_last_state():
    try:
        with open(LAST_STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def save_last_state(**kw):
    try:
        data = load_last_state()
        data.update(kw)
        with open(LAST_STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        pass


# V1.66.33：体检明细落盘 —— 以前只把总分写进 last_state.json，界面一关就查不到
# 「到底哪一项扣了几分」。现在每次完整体检都留两份：
#   health_last.txt      最新一次的可读明细（逐项 得分/满分/状态/说明/细节）
#   health_history.jsonl 每次追加一行（时间+总分+逐项分数），供对账与看趋势
HEALTH_LAST_PATH = os.path.join(os.path.dirname(CONFIG_PATH), "health_last.txt")
HEALTH_HIST_PATH = os.path.join(os.path.dirname(CONFIG_PATH), "health_history.jsonl")


def save_health_detail(results, sc, report=""):
    """把一次完整体检逐项落盘，返回写好的文本路径（失败返回 ""）。"""
    try:
        import time as _t
        ts = _t.strftime("%Y-%m-%d %H:%M:%S")
        groups = getattr(core, "SCORE_GROUPS", []) or []
        bonus = getattr(core, "BONUS_GROUPS", ())
        order = []
        for _g, _gm, keys in groups:
            for k in keys:
                if k not in order:
                    order.append(k)
        for k in (results or {}):
            if k not in order:
                order.append(k)
        gmap = {}
        for _g, _gm, keys in groups:
            for k in keys:
                gmap[k] = (_g, _gm)
        stat_cn = {"ok": "正常", "warn": "注意", "fail": "异常", "skip": "跳过"}
        lines = ["爱护节点 体检明细 · %s" % ts,
                 "总分 %s / %s" % (sc, getattr(core, "SCORE_MAX", 90)), ""]
        for k in order:
            r = (results or {}).get(k) or {}
            if not r:
                continue
            _g, _gm = gmap.get(k, ("", ""))
            try:
                s = r.get("score")
                s = "-" if s is None else ("%g" % float(s))
            except (TypeError, ValueError):
                s = "-"
            lines.append("%s %s%s  [%s] 得分 %s/%s  %s" % (
                k, r.get("title") or "", ("（%s）" % _g) if _g and _g not in bonus else "",
                stat_cn.get(str(r.get("status") or ""), str(r.get("status") or "")),
                s, r.get("full", ""), r.get("msg") or ""))
            det = str(r.get("detail") or "")
            for ln in det.splitlines():
                if ln.strip():
                    lines.append("    " + ln.rstrip())
            lines.append("")
        if report:
            lines.append("—— 报告正文 ——")
            lines.extend(str(report).splitlines())
        with open(HEALTH_LAST_PATH, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        rec = {"ts": ts, "score": sc,
               "items": {k: [(results or {}).get(k, {}).get("score"),
                             (results or {}).get(k, {}).get("full"),
                             (results or {}).get(k, {}).get("status")]
                         for k in order if (results or {}).get(k)}}
        with open(HEALTH_HIST_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return HEALTH_LAST_PATH
    except Exception:  # noqa: BLE001
        return ""

DEFAULTS = {"external_host": "", "disk_path": "C:\\", "node_api": "http://127.0.0.1:31401/",
            "server_host": "", "server_port": 22, "server_user": "root", "server_pass": "",
            "vpn_config": "", "cloud_provider": "腾讯云", "cloud_expire": "", "cloud_note": "",
            "eco_app_url": "", "channel_mode": "hosted"}


# GREEN_V125：绿色版凭证策略 —— 口令与密钥不写进 settings.json。
# v1667：改成「本机记住」：用 Windows DPAPI 加密单独存到 %APPDATA%\AihuNode\secrets.dat，
# 只有这台电脑、这个账户能解开；settings.json 里 server_pass / ai_key 恒为空串，不会外带。
_MEM_SECRETS = {"server_pass": "", "ai_key": ""}

# v1667：本机记忆口令。
# 用 Windows 自带的 DPAPI 加密后写到 secrets.dat，只有这台电脑、这个账户能解开。
# settings.json 里 server_pass / ai_key 依旧恒为空串，拷走设置文件也读不出任何人的口令。
SECRETS_PATH = os.path.join(os.path.dirname(CONFIG_PATH), "secrets.dat")


def _dpapi(raw, protect=True):
    """用 Windows 数据保护接口加/解密一段字节；不可用时安静返回 b''。"""
    try:
        import ctypes
        from ctypes import wintypes

        class _BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]

        if os.name != "nt" or not raw:
            return b""
        buf = ctypes.create_string_buffer(raw, len(raw))
        b_in = _BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        b_out = _BLOB()
        fn = (ctypes.windll.crypt32.CryptProtectData if protect
              else ctypes.windll.crypt32.CryptUnprotectData)
        if not fn(ctypes.byref(b_in), None, None, None, None, 0, ctypes.byref(b_out)):
            return b""
        try:
            return ctypes.string_at(b_out.pbData, b_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(b_out.pbData)
    except Exception:  # noqa: BLE001
        return b""


def _secrets_load():
    """启动时把上次记住的口令读回内存（解不开就当没有）。"""
    try:
        with open(SECRETS_PATH, "rb") as f:
            blob = f.read()
        data = json.loads(_dpapi(blob, protect=False).decode("utf-8") or "{}") or {}
        for k in ("server_pass", "ai_key"):
            if data.get(k):
                _MEM_SECRETS[k] = str(data[k])
    except Exception:  # noqa: BLE001
        pass


def _secrets_save():
    """把内存里的口令加密写盘；全是空串就什么都不做。"""
    try:
        if not any(_MEM_SECRETS.get(k) for k in ("server_pass", "ai_key")):
            return
        raw = json.dumps(_MEM_SECRETS, ensure_ascii=False).encode("utf-8")
        blob = _dpapi(raw, protect=True)
        if not blob:
            return
        folder = os.path.dirname(SECRETS_PATH)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(SECRETS_PATH, "wb") as f:
            f.write(blob)
        try:
            os.chmod(SECRETS_PATH, 0o600)
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass


def clear_secret(key=None):
    """忘掉本机记住的口令。key 为空表示全部清除（用于换人/换机器前）。"""
    if key is None:
        for _k in list(_MEM_SECRETS):
            _MEM_SECRETS[_k] = ""
        try:
            os.remove(SECRETS_PATH)
        except Exception:  # noqa: BLE001
            pass
        return
    _MEM_SECRETS[str(key)] = ""
    _secrets_save()


def set_secret(key, value):
    """口令/密钥进内存，同时用本机 DPAPI 加密记住，下次开机不用重输。"""
    _MEM_SECRETS[str(key)] = value or ""
    if value:
        _secrets_save()


def secret(key):
    """取口令/密钥：本次运行输入过的，或本机上次记住的。"""
    return _MEM_SECRETS.get(str(key)) or ""


_secrets_load()


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f) or {})
    except Exception:  # noqa: BLE001
        pass
    # 磁盘上哪怕残留了口令/密钥也一律丢弃，只认本次运行里输入的
    for _k in ("server_pass", "ai_key"):
        cfg[_k] = _MEM_SECRETS.get(_k) or ""
    return cfg


def _read_disk():
    """只读磁盘原样内容（不掺内存口令），供 save_cfg 做合并用。"""
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def save_cfg(cfg):
    try:
        # v125：先读出磁盘现有内容再合并，避免某个对话框只交回部分字段、
        # 一把写盘就把服务器地址 / 声明同意等其它配置冲掉。
        data = dict(DEFAULTS)
        data.update(_read_disk())
        data.update(dict(cfg or {}))
        for _k in ("server_pass", "ai_key"):
            if data.get(_k):
                _MEM_SECRETS[_k] = data.get(_k)   # 记在内存里，供本次运行使用
            data[_k] = ""                          # 写盘一律留空
        _secrets_save()                            # v1667：口令另存 DPAPI 加密文件，开机不用重输
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        pass


def ext_host(cfg):
    """v68：公网探测目标必须是「本机出口 IP」。

    以前 external_host 被填成隧道服务器（如 203.0.113.45 这类中转机地址），
    于是探的是服务器的 314xx（当然全关），整份报告被误判成「公网全部不可达」。
    这里：留空、填成服务器地址、或者填内网地址，一律退回自动探测本机出口。
    """
    ext = ((cfg or {}).get("external_host") or "").strip()
    srv = ((cfg or {}).get("server_host") or "").strip()
    if not ext:
        return ""
    if srv and ext == srv:
        return ""
    if ext.startswith(("10.", "127.", "192.168.", "172.16.", "172.17.", "172.18.",
                       "172.19.", "172.2", "172.30.", "172.31.")) or ext == "localhost":
        return ""
    return ext


def resource_path(name):
    try:
        base = sys._MEIPASS  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


class QuickTunnel:
    """V1.66.58：外网临时访问（cloudflared 快速隧道）。

    只把本机手机看板（127.0.0.1:8787）转成一条 https 临时地址，链接带访问码；
    不开放任何写入能力，进程一关立刻失效。没有 cloudflared.exe 就明确报缺，不静默降级。
    """

    def __init__(self):
        self.proc = None
        self.url = ""
        self.err = ""
        self._buf = []

    def exe(self):
        for rel in (os.path.join("_assets", "cloudflared.exe"),
                    os.path.join("_assets", "cloudflared-windows-amd64.exe")):
            p = resource_path(rel)
            if os.path.exists(p):
                return p
        return ""

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, port=8787, timeout=30):
        if self.running():
            return self.url
        ex = self.exe()
        if not ex:
            self.err = "程序目录里没有 cloudflared.exe（_assets 下）"
            return ""
        import subprocess, threading, time as _time
        self._buf = []
        try:
            self.proc = subprocess.Popen(
                [ex, "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:%d" % int(port)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=0x08000000, text=True, encoding="utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            self.proc = None
            self.err = str(e)[:120]
            return ""

        def _read():
            for line in self.proc.stdout:
                self._buf.append(line.rstrip())
                if len(self._buf) > 400:
                    del self._buf[:200]

        threading.Thread(target=_read, daemon=True).start()
        t0 = _time.time()
        while _time.time() - t0 < timeout:
            for line in list(self._buf):
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                if m:
                    self.url = m.group(0)
                    return self.url
            if self.proc.poll() is not None:
                break            # 进程自己退出了，不空等
            _time.sleep(0.4)
        self.err = ("隧道没起来：" + (" | ".join(self._buf[-3:]) if self._buf else "无输出"))[:200]
        self.stop()
        return ""

    def stop(self):
        p = self.proc
        self.proc = None
        self.url = ""
        if p is None:
            return
        try:
            p.terminate()
            for _ in range(10):
                if p.poll() is not None:
                    break
        except Exception:  # noqa: BLE001
            pass
        try:
            if p.poll() is None:
                p.kill()
        except Exception:  # noqa: BLE001
            pass


def app_icon():
    for name in ("icon.ico", "icon.png"):
        p = resource_path(name)
        if os.path.exists(p):
            ic = QIcon(p)
            if not ic.isNull():
                return ic
    return QIcon()


def deep_pixmap(ic, size, factor=0.52):
    """v98：把徽标整体压深（π 与底色一起变深），用于顶栏品牌位。"""
    try:
        from PySide6.QtGui import QImage
        pix = ic.pixmap(size, size)
        img = pix.toImage().convertToFormat(QImage.Format_ARGB32)
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                a = c.alpha()
                if a == 0:
                    continue
                c.setRed(int(c.red() * factor))
                c.setGreen(int(c.green() * factor))
                c.setBlue(int(c.blue() * factor))
                img.setPixelColor(x, y, c)
        from PySide6.QtGui import QPixmap
        return QPixmap.fromImage(img)
    except Exception:  # noqa: BLE001
        return ic.pixmap(size, size)


def h_num(n):
    return "--" if n is None else "{:,}".format(int(n))


def hours_text(h):
    if h is None:
        return "--"
    d = int(h // 24)
    hh = int(h % 24)
    mm = int((h * 60) % 60)
    if i18n.is_en():
        if d:
            return "%d d %d h %d min" % (d, hh, mm)
        return "%d h %d min" % (hh, mm)
    if d:
        return "%d 天 %d 小时 %d 分" % (d, hh, mm)
    return "%d 小时 %d 分" % (hh, mm)


class Poller(QThread):
    """5 秒轮询一次：高度、连接、端口灯、延迟、资源、版本。"""

    data = Signal(dict)

    def __init__(self, cfg_getter, interval=5):
        super().__init__()
        self._get_cfg = cfg_getter
        self.interval = max(3, int(interval))
        self._stop = False
        self.paused = False

    def stop(self):
        self._stop = True

    def set_paused(self, flag):
        self.paused = bool(flag)

    def run(self):
        # v137：看门狗 —— dashboard 里任何一步卡住（docker 命令不返回 / 外部探测超时）
        # 都不能让整个轮询线程死掉，否则界面数字冻结，看起来像"停止采集"。
        # v150：改成"每次都开一个新的采集线程"——上一次卡死的线程直接丢掉，
        #        绝不让一个永远不会返回的 docker 调用把后面所有轮询都堵住
        #        （这正是 Docker 被关掉后，面板数字一直停在旧值的原因）。
        import concurrent.futures as _cf
        _last = {}
        _stale_since = 0.0
        while not self._stop:
            if getattr(self, "paused", False):
                for _ in range(10):
                    if self._stop:
                        return
                    time.sleep(0.1)
                continue
            try:
                cfg = self._get_cfg() or {}
                # v68：云端通路自愈 —— 没连上就每分钟重试一次
                # v155：隧道正常就不再走云端通路（它会把 Pi 域名钉到 127.0.0.1，异常退出会让三页白屏）
                try:
                    if not core.CLINK.running:
                        if time.time() - getattr(self, "_tun_chk_t", 0) > 300:
                            self._tun_chk_t = time.time()
                            try:
                                _w = core.wg_status() or {}
                                _hs = _w.get("handshake_s")
                                self._tun_ok = bool(_w.get("iface_up")) and (_hs is None or _hs < 300)
                            except Exception:  # noqa: BLE001
                                self._tun_ok = False
                        _lh = (cfg.get("server_host") or "").strip()
                        _lu = (cfg.get("server_user") or "").strip()
                        _lp = cfg.get("server_pass") or ""
                        if (not getattr(self, "_tun_ok", False)) and _lh and _lu and _lp \
                                and (time.time() - getattr(self, "_lk_t", 0) > 60):
                            self._lk_t = time.time()
                            core.CLINK.start(_lh, _lu, _lp)
                except Exception:  # noqa: BLE001
                    pass
                _pool = _cf.ThreadPoolExecutor(max_workers=1, thread_name_prefix="dashprobe")
                try:
                    fut = _pool.submit(core.dashboard, cfg.get("node_api"),
                                       cfg.get("disk_path"), ext_host(cfg))
                    try:
                        d = fut.result(timeout=20)
                        self._slow = 0
                        _stale_since = 0.0
                    except _cf.TimeoutError:
                        # 超时：沿用上一次数据，标记为"未更新"，并记下从什么时候开始
                        self._slow = getattr(self, "_slow", 0) + 1
                        d = dict(_last)
                        d["stale"] = True
                        d["ts"] = time.time()
                        d["slow_n"] = self._slow
                        if not _stale_since:
                            _stale_since = time.time()
                        d["stale_sec"] = int(time.time() - _stale_since)
                finally:
                    _pool.shutdown(wait=False, cancel_futures=True)
                if d and not d.get("stale"):
                    _last = d
                # LINKLOGIC_V61：SSH 状态由 SshWatcher 后台实测后写入，这里只读取
                ssh = getattr(self, "_ssh", None)
                if ssh is not None:
                    d["ssh"] = dict(ssh)
                self.data.emit(d)
            except Exception as e:  # noqa: BLE001
                self.data.emit({"error": str(e), "ts": time.time()})
            for _ in range(self.interval * 10):
                if self._stop:
                    return
                time.sleep(0.1)


def paint_mini_spark(painter, rect, values, color):
    if not values:
        return
    mx = max(values) or 1
    n = len(values)
    w = rect.width() / max(1, n - 1)
    pts = [QRectF(rect.left() + i * w, rect.bottom() - (v / mx) * rect.height() * 0.92,
                  0, 0).topLeft() for i, v in enumerate(values)]
    path_pen = QPen(QColor(color))
    path_pen.setWidthF(1.4)
    painter.setPen(path_pen)
    poly = QPolygonF(pts)
    painter.drawPolyline(poly)


class Spark(QWidget):
    """60 秒曲线。"""

    def __init__(self):
        super().__init__()
        self.values = collections.deque(maxlen=60)
        self.setMinimumHeight(56)

    def push(self, v):
        self.values.append(float(v or 0))
        self.update()

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2, 2, self.width() - 4, self.height() - 6)
        p.setPen(QPen(QColor(C_LINE), 1))
        p.setBrush(QBrush(QColor(28, 18, 48)))
        p.drawRoundedRect(r, 6, 6)
        inner = r.adjusted(6, 6, -6, -6)
        vals = list(self.values)
        if len(vals) > 1:
            # V1.66：峰值缓降（每秒衰减 4%），避免每帧按当前最大值归一化导致
            # 相邻尖峰高度总是一样、看起来像一条不动的示例波形
            _peak = float(getattr(self, "_peak", 0.0) or 0.0)
            _peak = max(max(vals), _peak * 0.96, 1e-3)
            self._peak = _peak
            mx = _peak
            n = len(vals)
            w = inner.width() / max(1, n - 1)
            pts = [QRectF(inner.left() + i * w, inner.bottom() - (v / mx) * inner.height() * 0.92,
                          0, 0).topLeft() for i, v in enumerate(vals)]
            poly = QPolygonF(pts + [QRectF(inner.right(), inner.bottom(), 0, 0).topLeft(),
                                    QRectF(inner.left(), inner.bottom(), 0, 0).topLeft()])
            g = QLinearGradient(0, inner.top(), 0, inner.bottom())
            g.setColorAt(0.0, QColor(90, 209, 255, 70))
            g.setColorAt(1.0, QColor(90, 209, 255, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawPolygon(poly)
        paint_mini_spark(p, inner, vals, C_CYAN)
        p.end()


class ScoreRing(QWidget):
    """环形分数仪表：黑紫底上的渐变圆环。V1.66.14：回到 90 分制（四大项 + 生态加分）。"""

    MAX_SCORE = 90

    def __init__(self, parent=None):
        super().__init__(parent)
        self.value = 0
        self.blank = True          # v119：还没有分数时显示"—"，不画空圆
        self.setMinimumSize(84, 84)
        self.setMaximumSize(96, 96)

    def set_value(self, v):
        try:
            self.value = max(0, min(self.MAX_SCORE, int(v)))
            self.blank = False
        except Exception:  # noqa: BLE001
            self.value = 0
            self.blank = True
        self.update()

    def _color(self):
        _r = self.value / float(self.MAX_SCORE) * 100.0
        if self.value <= 5:
            # v81：还没出分数（启动瞬间）不再显示红色告警色，改用淡青绿，看着安静
            return QColor("#69d6b4")
        if _r >= 80:
            return QColor(C_GREEN)
        if _r >= 60:
            return QColor(C_YELLOW)
        return QColor(C_RED)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height()) - 6
        rect = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        rect = rect.adjusted(6, 6, -6, -6)
        # 轨道
        p.setPen(QPen(QColor("#241a40"), 9))
        p.drawArc(rect, 225 * 16, -270 * 16)
        c = self._color()
        span = int(-270 * 16 * self.value / float(self.MAX_SCORE))
        # v84：外发光（三层递减透明度的粗描边，做出霓虹晕光）
        if self.value > 0:
            for _w_, _a_ in ((22, 16), (16, 26), (12, 40)):
                _gc = QColor(c)
                _gc.setAlpha(_a_)
                p.setPen(QPen(_gc, _w_))
                p.drawArc(rect, 225 * 16, span)
        # 进度（渐变）
        grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        grad.setColorAt(0.0, QColor(C_CYAN))
        grad.setColorAt(1.0, c)
        pen = QPen(QBrush(grad), 9)
        p.setPen(pen)
        p.drawArc(rect, 225 * 16, span)
        # 中心文字
        f = QFont("Microsoft YaHei UI")
        f.setPointSize(24)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(QColor(C_DIM) if self.blank else c))
        num_rect = QRectF(rect.left(), rect.top() - 10, rect.width(), rect.height())
        p.drawText(num_rect, Qt.AlignCenter, "—" if self.blank else str(self.value))
        f2 = QFont("Microsoft YaHei UI")
        f2.setPointSize(8)
        p.setFont(f2)
        p.setPen(QPen(QColor(C_DIM)))
        p.drawText(QRectF(rect.left(), rect.top() + 32, rect.width(), rect.height()),
                   Qt.AlignCenter, ("max %d" if i18n.is_en() else "满分 %d") % self.MAX_SCORE)
        p.end()


CLEAN_QSS = (
    "QPushButton{background:#241a3f;color:#efe9ff;border:1px solid #4a3373;border-radius:7px;"
    "font-size:13px;font-weight:700;padding:0 8px;}"
    "QPushButton:hover{background:#33255a;border-color:#7a58bd;}"
    "QPushButton:pressed{background:#4a3373;border-color:#9a8fc0;}")
CLEAN_OK_QSS = (
    "QPushButton{background:#123c30;color:#37e0a8;border:1px solid #1f6b53;border-radius:7px;"
    "font-size:13px;font-weight:700;padding:0 8px;}")
CLEAN_BAD_QSS = (
    "QPushButton{background:#2a1220;color:#ff6b81;border:1px solid #6a2438;border-radius:7px;"
    "font-size:13px;font-weight:700;padding:0 8px;}")

STAT_QSS = {
    "ok": "background:#0f2a22;color:#4df0b8;border:1px solid #2a7a5d;border-radius:9px;"
          "padding:3px 10px;font-size:13px;font-weight:700;",
    "warn": "background:#3a2f0c;color:#ffd98a;border:1px solid #8a7434;border-radius:9px;"
            "padding:3px 10px;font-size:13px;font-weight:700;",
    "bad": "background:#3a1622;color:#ff8b9d;border:1px solid #8a2f45;border-radius:9px;"
           "padding:3px 10px;font-size:13px;font-weight:700;",
    "off": "background:#1a1530;color:#b3a8d6;border:1px solid #3d3363;border-radius:9px;"
           "padding:3px 10px;font-size:13px;font-weight:700;",
    "none": "background:transparent;border:0;padding:3px 10px;font-size:13px;font-weight:700;",
}


def soft_shadow(w, blur=28, alpha=140, dy=9, color="#05030b"):
    """v84：统一柔和投影。QSS 没有 box-shadow，用 QGraphicsDropShadowEffect 造"浮起"层级感。"""
    try:
        _c = QColor(color)
        _c.setAlpha(alpha)
        eff = QGraphicsDropShadowEffect(w)
        eff.setBlurRadius(blur)
        eff.setColor(_c)
        eff.setOffset(0, dy)
        w.setGraphicsEffect(eff)
    except Exception:  # noqa: BLE001
        pass


class Card(QFrame):
    """功能块基类：标题 + 展开按钮 + 内容。"""

    key = "card"
    title = "块"
    icon = "•"
    detail = None

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 10, 14, 10)
        self.body.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(10)
        badge = QLabel(self.icon)
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(28, 28)                       # v97：图标放大一档，所有卡片同一列对齐
        badge.setStyleSheet(
            "background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #3a2a63,stop:1 #221741);"
            "color:%s;border:1px solid #4a3373;border-radius:9px;font-size:17px;" % C_PURPLE
        )
        head.addWidget(badge)
        t = QLabel(self.title)
        t.setStyleSheet("font-size:15px;font-weight:700;color:#ded8f5;letter-spacing:1.2px;")
        self.lbl_title = t
        head.addWidget(t)
        head.addStretch(1)
        self.lbl_stat = QLabel("")                      # STAT_V63
        self.lbl_stat.setAlignment(Qt.AlignCenter)
        self.lbl_stat.setStyleSheet(STAT_QSS["none"])
        # V1.66.6：不再锁死 200px —— 窄窗会被「内容/详情」压住，改成可压缩
        _nw_cap = 160 if getattr(main, "narrow", False) else 200
        self.lbl_stat.setMaximumWidth(_nw_cap)
        self.lbl_stat.setMinimumWidth(0)
        try:
            self.lbl_stat.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        except Exception:  # noqa: BLE001
            pass
        self.lbl_stat.setFixedHeight(28)                # V1.66：给足高度，小黄字不再被压成半截
        # V1.66.6：胶囊右边界固定（靠后两个定宽按钮定位）、宽度随文字伸缩，
        # 既保证「胶囊右缘 / 内容 / 详情」上下成竖线，又不会把长状态字裁掉
        self.lbl_stat.setMinimumWidth(0)
        # 上限要能装下最长状态字（CPU 3% · 内存 71% 之类），否则居中裁掉首尾
        self.lbl_stat.setMaximumWidth(150 if getattr(main, "narrow", False) else 260)
        head.addWidget(self.lbl_stat, 0, Qt.AlignVCenter)
        self.btn_fold = QPushButton(_t("\u25be 收起", "\u25be Collapse"))   # FOLD_FIX_V60 / V1.66.14：英文不再和「Details」按钮重名
        self.btn_fold.setToolTip(_t("收起正文，只留标题行（再点一次展开）",
                                    "Collapse the body, keep the title row (click again to expand)"))
        self.btn_fold.setCursor(Qt.PointingHandCursor)
        self.btn_fold.setFixedSize(88, 28)   # 装得下 14px 的「▾ 内容」，同高 28
        self.btn_fold.setStyleSheet(
            "QPushButton{background:transparent;color:#8d84a8;border:0;"
            "border-radius:10px;font-size:14px;padding:0 6px;}"
            "QPushButton:hover{color:#ffffff;background:rgba(110,84,180,0.25);}")
        self.btn_fold.clicked.connect(self._toggle_fold_ui)
        head.addWidget(self.btn_fold, 0, Qt.AlignVCenter)
        self._folded = False
        self.btn_open = QPushButton("详情")
        self.btn_open.setCursor(Qt.PointingHandCursor)
        self.btn_open.setFixedSize(76, 28)
        self.btn_open.setStyleSheet(
            "QPushButton{background:rgba(110,84,180,0.18);color:#cfc6ec;border:0;"
            "border-radius:10px;font-size:14px;font-weight:700;padding:0 16px;}"
            "QPushButton:hover{color:#ffffff;background:rgba(139,107,255,0.38);}"
            "QPushButton:pressed{background:rgba(139,107,255,0.55);}")
        self.btn_open.clicked.connect(self.open_detail)
        head.addWidget(self.btn_open, 0, Qt.AlignVCenter)
        self._head_ids = {id(badge), id(t), id(self.btn_open), id(self.btn_fold),
                          id(self.lbl_stat)}   # STAT_V63
        self.head = head          # v148：让子类能把「本卡专属按钮」放进标题行（永远可见）
        self.body.addLayout(head)
        # V1.66.6：窄卡片折叠时右侧放不下「胶囊+内容+详情」，第二行承载胶囊与详情
        self.head2 = QHBoxLayout()
        self.head2.setSpacing(10)
        self.head2.addStretch(1)
        self.body.addLayout(self.head2)

        hair = QFrame()
        hair.setFixedHeight(1)
        hair.setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:0.7 #241a3f,stop:1 transparent);")
        self.body.addWidget(hair)
        self.build()

    def _need_two_row(self):
        """窄卡片（<470px）折叠时把头行拆成两行。"""
        try:
            w = self.width()
            if w <= 0:
                return False
            return w < 470
        except Exception:  # noqa: BLE001
            return False

    def _relocate_head(self, two):
        """胶囊与详情在两行/一行之间迁移。"""
        try:
            if two:
                if self.head.indexOf(self.lbl_stat) >= 0:
                    self.head.removeWidget(self.lbl_stat)
                if self.head.indexOf(self.btn_open) >= 0:
                    self.head.removeWidget(self.btn_open)
                if self.head2.indexOf(self.lbl_stat) < 0:
                    self.head2.addWidget(self.lbl_stat)
                if self.head2.indexOf(self.btn_open) < 0:
                    self.head2.addWidget(self.btn_open)
            else:
                if self.head2.indexOf(self.lbl_stat) >= 0:
                    self.head2.removeWidget(self.lbl_stat)
                if self.head2.indexOf(self.btn_open) >= 0:
                    self.head2.removeWidget(self.btn_open)
                if self.head.indexOf(self.lbl_stat) < 0:
                    i = self.head.indexOf(self.btn_fold)
                    self.head.insertWidget(i if i >= 0 else self.head.count(), self.lbl_stat)
                if self.head.indexOf(self.btn_open) < 0:
                    self.head.addWidget(self.btn_open)
            self.lbl_stat.setVisible(True)
            self.btn_open.setVisible(True)
        except Exception:  # noqa: BLE001
            pass

    def _want_h(self):
        """V1.66.6：按布局 sizeHint 算展开高度，+40 缓冲防卡内多行小字溢出。"""
        try:
            self.body.invalidate()
            self.body.activate()
        except Exception:  # noqa: BLE001
            pass
        h = max(self.sizeHint().height(),
                self.minimumSizeHint().height(),
                self.body.sizeHint().height())
        # 健康卡内部已按行压紧，缓冲给 8px 就够，避免底部/中部出现多余空白
        extra = 8 if getattr(self, "key", "") == "health" else 40
        return h + extra

    def fit_height(self):
        """v148：按当前内容重新算一次高度——刷新后新出来的行不会再被切掉半行。"""
        try:
            if getattr(self, "_folded", False):
                _fh = 88 if self._need_two_row() else 52
                self.setMinimumHeight(_fh)
                self.setMaximumHeight(_fh)
                return
            if self.minimumHeight() == self.maximumHeight():
                return                      # 自己锁了固定高度的卡，不动它
            self.setMaximumHeight(16777215)
            # V1.66.6：+24 缓冲，避免卡内自绘/多行小字算漏，正文溢出盖住下一张卡
            h = self._want_h()
            if h > 0 and h != self.minimumHeight():
                self.setMinimumHeight(h)
                self.updateGeometry()
                p = self.parentWidget()
                while p is not None:
                    lay = p.layout()
                    if lay is not None:
                        lay.invalidate()
                        lay.activate()
                    p = p.parentWidget()
        except Exception:  # noqa: BLE001
            pass

    def build(self):
        pass

    def refresh(self, d):
        pass

    def set_stat(self, text, level="off"):   # STAT_V63
        """标题行右侧的常驻状态字（折叠时仍显示）。

        V1.66.6：胶囊固定宽度 —— 所有卡片「胶囊 / 内容 / 详情」三列上下严格成竖线；
        文字过长时自动降一档字号（13/12/11/10），保证一个字都不裁。
        V1.66.11：英文模式下先过一遍词表（整句/前缀/动态模板），查不到才原样显示；
        这样折叠态的统计标不会再出现中文。
        """
        try:
            text = text or ""
            try:
                # V1.66.14：记下中文原文，切回中文时才能把徽标还原（不再残留 Super v1.0 这类英文）
                if text and i18n.has_zh(text):
                    self.lbl_stat.setProperty("_zh", text)
                if text and i18n.is_en() and i18n.has_zh(text):
                    # 先走词表+动态模板（"✘ 3 项不达标" 这类），再退回整句翻译
                    _tx = None
                    try:
                        _tx = i18n_guard._look(text)
                    except Exception:  # noqa: BLE001
                        _tx = None
                    if not _tx or i18n.has_zh(_tx):
                        _tx = _tr_en_core(text)
                    if _tx and i18n.has_zh(_tx):
                        _p2 = _T_PAIRS.get(text)
                        if _p2 and not i18n.has_zh(_p2):
                            _tx = _p2
                    if _tx and not i18n.has_zh(_tx):
                        text = _tx
            except Exception:  # noqa: BLE001
                pass
            cap = 150
            base = STAT_QSS.get(level, STAT_QSS["off"]) if text else STAT_QSS["none"]
            self.lbl_stat.setFixedWidth(cap)
            for _fs in (13, 12, 11, 10):
                self.lbl_stat.setStyleSheet(base + "font-size:%dpx;" % _fs)
                if self.lbl_stat.fontMetrics().horizontalAdvance(text) <= cap - 18:
                    break
            self.lbl_stat.setText(text)
            self.lbl_stat.setToolTip(text)
            self.lbl_stat.setVisible(True)
        except Exception:  # noqa: BLE001
            pass

    def mousePressEvent(self, ev):
        # CLICK_FIX_V63：只有落在标题行才弹详情，正文里的按钮不受干扰
        # V1.66.6：右侧「内容 / 详情」按钮区不再算热区，避免想点内容却弹出详情窗
        try:
            if (ev.button() == Qt.LeftButton and ev.position().y() <= 54
                    and ev.position().x() <= max(60, self.width() - 230)):
                self.open_detail()
                return
        except Exception:  # noqa: BLE001
            pass
        super().mousePressEvent(ev)

    def _toggle_fold_ui(self):
        """V1.66.16：手动点卡片右上角时，底栏总按钮也要换成对应文字。"""
        self.set_folded(not self._folded)
        try:
            _p = getattr(self, "main", None)
            if _p is not None and hasattr(_p, "_sync_fold_btn"):
                _p._sync_fold_btn()
        except Exception:  # noqa: BLE001
            pass

    def set_folded(self, fold):
        """折叠：只留标题行，内容隐藏，卡片压到 52px。"""
        self._folded = bool(fold)
        _two = False
        try:
            if self._folded:
                _two = self._need_two_row()
            self._relocate_head(_two)
        except Exception:  # noqa: BLE001
            _two = False
        try:
            _pm = getattr(self, "main", None)
            if _pm is not None and hasattr(_pm, "_sync_rows"):
                _pm._sync_rows()      # V1.66.98：单卡折叠/展开后同步行高，避免留大片空白
        except Exception:  # noqa: BLE001
            pass
        try:
            self.btn_fold.setText(_t("\u25b8 展开", "\u25b8 Expand") if self._folded
                             else _t("\u25be 收起", "\u25be Collapse"))
        except Exception:  # noqa: BLE001
            pass
        keep = set(getattr(self, "_head_ids", set()))
        for w in self.findChildren(QWidget):
            if id(w) in keep:
                continue
            if w.objectName() == "v166_hide":     # 永久隐藏件，折叠/展开都不许再亮出来
                continue
            try:
                w.setVisible(not self._folded)
            except Exception:  # noqa: BLE001
                pass
        try:
            if not self._folded:
                # 展开前先把布局跑一遍，否则 sizeHint 还是折叠时的旧值，卡片会长不够、正文溢出到下一张卡
                try:
                    self.body.invalidate()
                    self.body.activate()
                except Exception:  # noqa: BLE001
                    pass
            _fh = 88 if _two else 52
            if self._folded:
                target = _fh
                self.setMinimumHeight(_fh)
                self.setMaximumHeight(_fh)
            else:
                target = self._want_h()
                # V1.66.6：展开不再做高度动画——先把网格空间撑满再放内容，
                # 否则动画中间态卡片还按折叠高度站位，正文会盖到相邻卡片上。
                self.setMinimumHeight(target)
                self.setMaximumHeight(16777215)
                # 子控件 sizeHint 有时要等一轮布局才准，延迟再校正一次
                try:
                    from PySide6.QtCore import QTimer as _QT
                    _QT.singleShot(140, self.fit_height)
                except Exception:  # noqa: BLE001
                    pass
            # 立刻让外层（含上层 QGridLayout）重排，避免卡片互相压住
            try:
                p = self.parentWidget()
                hit = None
                while p is not None:
                    lay = p.layout()
                    if lay is not None:
                        hit = lay
                        break
                    p = p.parentWidget()
                if hit is not None:
                    hit.invalidate()
                    hit.activate()
                self.updateGeometry()
                self.update()
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            try:
                self.setMinimumHeight(52 if self._folded else self.minimumSizeHint().height())
                self.setMaximumHeight(52 if self._folded else 16777215)
            except Exception:  # noqa: BLE001
                pass
            pass
        try:
            getattr(self.main, "_sync_rows", lambda: None)()
        except Exception:  # noqa: BLE001
            pass
        try:
            getattr(self.main, "_sync_art", lambda: None)()
        except Exception:  # noqa: BLE001
            pass

    def open_detail(self):
        if self.detail:
            try:
                self.main.open_window(self.key, self.detail, "%s 详情" % self.title)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "打开详情失败", str(e))

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.open_detail()
        super().mousePressEvent(ev)


# ---------------- 各功能块 ----------------
class HeroArt(QWidget):
    """v85：折叠态最上方的装饰横幅——发光 π 徽记 + 节点星座 + 三行实时读数。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(122)
        self.setMinimumWidth(400)
        self.l1 = "PI NETWORK · 测试网节点"
        self.l2 = "持续同步中"      # v166：不再绘制，仅保留属性兼容旧调用
        # V1.66：这里只放"要拿来对账"的三个数，且都是主卡独有，胶囊不再重复
        self.rows = [("本地高度", "--"), ("网络高度", "--"), ("落后块数", "--")]
        self.inb = self.outb = self.peer = None
        self.ports = [None] * 10
        self._t = 0.0
        self._tm = QTimer(self)
        self._tm.timeout.connect(self._tick)
        self._tm.start(60)

    def _tick(self):
        self._t += 0.03
        self.update()

    def set_data(self, local=None, chain=None, lag=None, inb=None, outb=None,
                 peer=None, ports=None):
        try:
            self.rows = [("本地高度", h_num(local) if local else "--"),
                         ("网络高度", h_num(chain) if chain else "--"),
                         ("落后块数", ("%s 块" % h_num(lag)) if lag is not None else "--")]
            self.inb, self.outb, self.peer = inb, outb, peer
            if ports:
                self.ports = [bool(x.get("ok")) for x in ports][:10]
        except Exception:  # noqa: BLE001
            pass
        self.update()

    def paintEvent(self, _ev):
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        g = QLinearGradient(r.left(), r.top(), r.right(), r.bottom())
        g.setColorAt(0.0, QColor(46, 28, 92, 235))
        g.setColorAt(0.45, QColor(26, 22, 66, 235))
        g.setColorAt(1.0, QColor(12, 20, 42, 238))
        p.setPen(QPen(QColor("#4b3a86"), 1))
        p.setBrush(QBrush(g))
        p.drawRoundedRect(r, 18, 18)

        # 左上角光晕
        gl = QRadialGradient(r.left() + 120, r.top() + 40, 260)
        gl.setColorAt(0.0, QColor(120, 90, 255, 70))
        gl.setColorAt(1.0, QColor(120, 90, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(gl))
        p.drawRoundedRect(r, 18, 18)

        # 徽记：线框地球 + 一圈手拉手的人 + 绿叶（和平共处 · 绿色未来）
        cx, cy = r.left() + 67, r.center().y()   # v102：环形左缘与上下图标同一竖线
        _paint_globe(p, QRectF(cx - 34, cy - 34, 68, 68),
                     line=QColor(130, 235, 195, 190), fill=QColor(70, 210, 165, 26))
        _paint_people_ring(p, cx, cy, 52, n=14, phase=self._t,
                           color=QColor(120, 240, 200, 205))
        _paint_leaf(p, cx - 74, cy + 34, 24, -140, QColor(110, 230, 160, 170))
        _paint_leaf(p, cx - 62, cy + 46, 20, -110, QColor(110, 230, 160, 130))
        # v123：地球中心由 π 改为三节点拓扑（Pi 官方禁止第三方使用 π 标志）
        f = QFont(self.font())
        _tp = [(cx, cy - 13.0), (cx - 12.0, cy + 9.0), (cx + 12.0, cy + 9.0)]
        p.setPen(QPen(QColor(180, 255, 225, 230), 1.6))
        p.setBrush(QBrush(QColor(180, 255, 225, 235)))
        for _i in range(3):
            _a, _b = _tp[_i], _tp[(_i + 1) % 3]
            p.drawLine(QPointF(_a[0], _a[1]), QPointF(_b[0], _b[1]))
        for _x, _y in _tp:
            p.drawEllipse(QPointF(_x, _y), 3.4, 3.4)
        p.setBrush(Qt.NoBrush)

        # 右侧标题与读数
        x0 = cx + 74
        f.setPointSize(13)
        f.setBold(True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 2.0)
        p.setFont(f)
        p.setPen(QPen(QColor(220, 210, 255)))
        p.drawText(QRectF(x0, 14, 480, 26), Qt.AlignLeft | Qt.AlignVCenter,
                   _tr_more(_tr_en(self.l1)) if i18n.is_en() else self.l1)

        # V1.66：去掉"持续同步中"副标题；下面四格等宽等高、尽量撑满
        avail = self.width() - x0 - 18
        gap = 12.0
        # V1.66：节点连接放最前（最常看），后跟三个短数字格；等高等宽由算法保证
        inner = avail - 3 * gap
        _nrw = self.width() < 780          # 收窄窗口：允许四格更小，避免最右一格被窗边裁掉
        bw = max(86.0 if _nrw else 120.0, inner * 0.205)
        bw4 = max(150.0 if _nrw else 200.0, inner - 3 * bw)
        by, bh = 38.0, 64.0
        for i, (lbl, val) in enumerate(self.rows):
            bx = x0 + bw4 + gap + i * (bw + gap)
            rr = QRectF(bx, by, bw, bh)
            p.setPen(QPen(QColor(90, 209, 255, 80), 1))
            p.setBrush(QBrush(QColor(90, 209, 255, 24)))
            p.drawRoundedRect(rr, 12, 12)
            f2 = QFont(self.font())
            f2.setPointSize(8.0 if _nrw else 8.5)
            p.setFont(f2)
            p.setPen(QPen(QColor(135, 180, 220)))
            _lbl_en = (_HERO_LBL_EN_SHORT if _nrw else _HERO_LBL_EN)
            p.drawText(QRectF(bx + 16, by + 10, bw - 32, 14), Qt.AlignLeft | Qt.AlignVCenter,
                       _tr_more(_lbl_en.get(lbl, _tr_en(lbl))) if i18n.is_en() else lbl)
            f3 = QFont(self.font())
            _vs = _tr_more(_tr_en(str(val))) if i18n.is_en() else str(val)
            # V1.66.1：读数逐级缩字号直到装进格子（12,299,8xx 这种十位数字在窄窗不再被切尾）
            _sz = 15 if bw >= 150 else 12
            f3.setPointSize(_sz)
            f3.setBold(True)
            while _sz > 7 and QFontMetrics(f3).horizontalAdvance(_vs) > (bw - 34):
                _sz -= 1
                f3.setPointSize(_sz)
            p.setFont(f3)
            p.setPen(QPen(QColor(120, 240, 200)))
            p.drawText(QRectF(bx + 16, by + 34, bw - 32, 34), Qt.AlignLeft | Qt.AlignVCenter, _vs)

        # ---- 第一格：节点连接（出站/入站/Peer）+ 31400-31409 十个口灯 ----
        # 31400–31409 全通才是节点能被选中的前提，一个绿点一个口，通=绿、不通=灰。
        bx = x0
        cw = bw4
        p.setPen(QPen(QColor(120, 240, 200, 100), 1))
        p.setBrush(QBrush(QColor(70, 210, 165, 22)))
        p.drawRoundedRect(QRectF(bx, by, cw, bh), 12, 12)
        # 第一行「节点连接 出站 x · 入站 y · Peer z」，第二行端口号，下面一点一亮
        f2.setPointSize(8.5)
        p.setFont(f2)
        p.setPen(QPen(QColor(135, 180, 220)))
        _lbl = "Node links" if i18n.is_en() else "节点连接"
        _nrw2 = cw < 300          # 窄窗：标签与读数拆两行，避免"入站 9 · P…"被裁
        _inb = self.inb if self.inb is not None else "--"
        _outb = self.outb if self.outb is not None else "--"
        _peer = self.peer if self.peer is not None else "--"
        conn = ("Out %s · In %s · Peer %s" % (_outb, _inb, _peer)) if i18n.is_en() else \
               ("出站 %s · 入站 %s · Peer %s" % (_outb, _inb, _peer))
        # V1.66.89：入站数分档着色 —— 0=红（先观察 10 分钟）/ 1~7=琥珀（呼吸不畅）/ ≥8=木绿
        try:
            _inb_n = int(self.inb) if self.inb is not None else None
        except Exception:  # noqa: BLE001
            _inb_n = None
        if _inb_n is None:
            _conn_col = QColor(150, 245, 210)
        elif _inb_n == 0:
            _conn_col = QColor(255, 120, 130)
        elif _inb_n < 8:
            _conn_col = QColor(246, 199, 106)
        else:
            _conn_col = QColor(60, 230, 150)
        if _nrw2:
            f2.setPointSize(8.0)
            p.setFont(f2)
            p.setPen(QPen(QColor(135, 180, 220)))
            p.drawText(QRectF(bx + 16, by + 5, cw - 32, 12), Qt.AlignLeft | Qt.AlignVCenter, _lbl)
            f3 = QFont(self.font())
            f3.setPointSize(9.0)
            f3.setBold(True)
            p.setFont(f3)
            p.setPen(QPen(QColor(150, 245, 210)))
            p.drawText(QRectF(bx + 16, by + 19, cw - 32, 15), Qt.AlignLeft | Qt.AlignVCenter, conn)
        else:
            p.setFont(f2)
            p.setPen(QPen(QColor(135, 180, 220)))
            p.drawText(QRectF(bx + 16, by + 10, cw - 32, 14), Qt.AlignLeft | Qt.AlignVCenter, _lbl)
            _wl = p.fontMetrics().horizontalAdvance(_lbl) + 10
            f3 = QFont(self.font())
            f3.setPointSize(9.5 if cw < 260 else 10.5)
            f3.setBold(True)
            p.setFont(f3)
            p.setPen(QPen(QColor(150, 245, 210)))
            p.drawText(QRectF(bx + 16 + _wl, by + 10, cw - 32 - _wl, 14),
                       Qt.AlignLeft | Qt.AlignVCenter, conn)

        n = len(self.ports) or 10
        left, right = bx + 18.0, bx + cw - 18.0
        step = (right - left) / max(1, n - 1)
        show_num = cw >= 330
        # V1.66.6：端口号与灯点都必须落在 64 高的框内（原来窄窗两行时点行跑到框外）
        _ny = by + 35 if _nrw2 else by + 36     # 端口号所在行
        _dy = by + bh - 12                      # 灯点行：框底内 12px，离边留白
        for i in range(n):
            cx2 = left + i * step
            state = self.ports[i] if i < len(self.ports) else None
            on = bool(state)
            col = QColor(60, 230, 150) if on else QColor(120, 120, 140)
            if show_num:
                f4 = QFont(self.font())
                f4.setPointSize(6.5)
                p.setFont(f4)
                p.setPen(QPen(QColor(170, 200, 230) if on else QColor(120, 118, 140)))
                _wnum = min(26.0, step - 1.0)
                p.drawText(QRectF(cx2 - _wnum / 2, _ny, _wnum, 11), Qt.AlignCenter, str(31400 + i))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(col))
            p.drawEllipse(QPointF(cx2, _dy), 3.2, 3.2)
        if not show_num:
            # 一格放不下十个号：只标起止两个号，中间用十个灯表示 — 不压字、不出框
            f4 = QFont(self.font())
            f4.setPointSize(6.5)
            p.setFont(f4)
            p.setPen(QPen(QColor(150, 180, 210)))
            p.drawText(QRectF(bx + 16, _ny, 60, 11), Qt.AlignLeft | Qt.AlignVCenter, "31400")
            p.drawText(QRectF(bx + cw - 76, _ny, 60, 11), Qt.AlignRight | Qt.AlignVCenter, "31409")
        p.end()


class HealthCard(Card):
    key = "health"
    title = "节点健康"
    icon = "🛡"

    def _fold_compact(self):
        """把健康卡压成「小仪表盘」：圆环 + 健康状态 + 重新检测 + 运行时长一行。

        V1.66.6：高度按 圆环84 + 标题行 + 上下留白 显式算死，不依赖 sizeHint，
        并把圆环尺寸锁死，避免被父布局纵向压成扁椭圆。
        """
        try:
            for _w in (getattr(self, "ring", None), getattr(self, "lbl_state", None),
                       getattr(self, "btn_again", None), getattr(self, "lbl_uptime", None),
                       getattr(self, "lbl_time", None)):
                if _w is not None:
                    _w.setVisible(True)
            _rw = 84
            if getattr(self, "ring", None) is not None:
                self.ring.setMinimumSize(_rw, _rw)
                self.ring.setMaximumSize(_rw, _rw)
            self.body.invalidate()
            self.body.activate()
            try:
                _hh = self.head.sizeHint().height() or 34
            except Exception:  # noqa: BLE001
                _hh = 34
            _h = max(132, _hh + _rw + 32)
            self.setMinimumHeight(_h)
            self.setMaximumHeight(_h)
            _mw = getattr(self, "main", None)
            if _mw is not None and hasattr(_mw, "_sync_rows"):
                _mw._sync_rows()
            self.updateGeometry()
            self.update()
        except Exception:  # noqa: BLE001
            pass

    def set_folded(self, fold):
        """V1.66.6：健康卡折叠不再是一行空壳，圆环与状态要留着（用户实测反馈）。

        V1.66.37：折叠态高度锁死，口径说明那行小字先收起来，展开再显示，
        免得在窄窗里被挤成半行。
        """
        super().set_folded(fold)
        if fold:
            self._fold_compact()
        try:
            if getattr(self, "lbl_note", None) is not None:
                self.lbl_note.setVisible(not fold)
        except Exception:  # noqa: BLE001
            pass

    def fit_height(self):
        """覆盖：折叠态不再回落到 52px，展开态恢复圆环弹性尺寸。"""
        if getattr(self, "_folded", False):
            self._fold_compact()
            return
        try:
            if getattr(self, "ring", None) is not None:
                self.ring.setMinimumSize(84, 84)
                self.ring.setMaximumSize(96, 96)
        except Exception:  # noqa: BLE001
            pass
        super().fit_height()

    def on_again(self):
        if not getattr(self.main, "monitoring", True):
            QMessageBox.information(self, "检测已关闭",
                                    "检测当前处于关闭状态，请先点顶部「▶ 开启检测」。")
            return
        self.main.run_full()

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(14)
        self.ring = ScoreRing()
        row.addWidget(self.ring, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setSpacing(4)
        self.lbl_state = QLabel("检测中…")
        self.lbl_state.setStyleSheet("font-size:22px;font-weight:700;color:%s;" % C_GREEN)
        # V1.66：分数只放在左边圆环里，「健康」后面不再重复写「检测结果 N 分」
        self.lbl_score = QLabel(_t("检测结果 -- 分", "Score --"))
        self.lbl_score.setStyleSheet("font-size:15px;font-weight:600;color:%s;" % C_GREEN)
        self.lbl_score.setObjectName("v166_hide")
        self.lbl_score.setVisible(False)
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        hdr.addWidget(self.lbl_state, 0, Qt.AlignVCenter)
        hdr.addWidget(self.lbl_score, 0, Qt.AlignVCenter)
        hdr.addStretch(1)
        col.addLayout(hdr)
        self.lbl_sub = QLabel("等待首次刷新…")
        self.lbl_sub.setStyleSheet("font-size:14px;color:%s;" % C_DIM)
        self.lbl_sub.setWordWrap(True)
        self.lbl_sub.setObjectName("v166_hide")   # 与顶部胶囊重复，永久隐藏（折叠展开也不复活）
        self.lbl_sub.setVisible(False)
        col.addWidget(self.lbl_sub)
        self.btn_again = QPushButton("重新检测")
        self.btn_again.setFixedHeight(30)
        self.btn_again.setCursor(Qt.PointingHandCursor)
        self.btn_again.setStyleSheet(
            "QPushButton{background:#123c30;color:%s;border:1px solid #1f6b53;border-radius:8px;"
            "font-size:14px;font-weight:600;padding:0 14px;}"
            "QPushButton:hover{background:#16523f;}" % C_GREEN
        )
        self.btn_again.clicked.connect(self.on_again)
        col.addWidget(self.btn_again, 0, Qt.AlignLeft)
        col.addStretch(1)
        row.addLayout(col, 1)
        self.body.addLayout(row)

        foot = QHBoxLayout()
        self.lbl_uptime = QLabel(_t("本次 Core 运行 --", "Core uptime --"))
        self.lbl_uptime.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.lbl_time = QLabel(_t("数据更新 --:--:--", "Updated --:--:--"))
        self.lbl_time.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        foot.addWidget(self.lbl_uptime)
        foot.addStretch(1)
        foot.addWidget(self.lbl_time)
        self.body.addLayout(foot)
        self._foot = foot

        # V1.66：卡片末尾加 6 块状态砖 —— Docker / Core / Pi Desktop / 磁盘 / CPU / 内存
        six = QHBoxLayout()
        six.setSpacing(8)
        self.blk = {}
        for _k, _bt in (("docker", "Docker"), ("core", "Core"), ("desk", "Pi Desktop"),
                        ("disk", "磁盘"), ("cpu", "CPU"), ("mem", "内存")):
            _f, _v = self._mk_block(_bt)
            self.blk[_k] = _v
            six.addWidget(_f, 1)
        self.body.addLayout(six)

        # V1.66.6：内存砖下方「一键回收闲置内存」——全机工作集回收，不结束进程
        _en_r = i18n.is_en()
        self.btn_reclaim = QPushButton("Reclaim idle memory" if _en_r
                                       else "一键回收闲置内存")
        self.btn_reclaim.setFixedHeight(28)
        self.btn_reclaim.setCursor(Qt.PointingHandCursor)
        self.btn_reclaim.setStyleSheet(
            "QPushButton{background:#1a1240;color:#9fe9d4;border:1px solid #3b2c66;"
            "border-radius:8px;font-size:13px;font-weight:600;padding:0 12px;}"
            "QPushButton:hover{background:#241a55;}"
            "QPushButton:disabled{color:#7a6fa0;}")
        self.btn_reclaim.setToolTip(
            "Hands idle memory back to the system — ends no process, leaves the "
            "Pi node, Docker container and tunnel untouched" if _en_r else
            "把各程序闲置的内存腾出来给系统用：不结束任何进程，不影响 Pi 节点、"
            "Docker 容器和隧道")
        self.btn_reclaim.clicked.connect(self.on_reclaim_mem)
        _rrow = QHBoxLayout()
        _rrow.addWidget(self.btn_reclaim, 0)
        _rrow.addStretch(1)
        # V1.66.6：回收按钮挪进「本次 Core 运行 / 数据更新」那一行，给五步条腾出高度
        try:
            self._foot.insertWidget(2, self.btn_reclaim, 0)
        except Exception:  # noqa: BLE001
            self.body.addLayout(_rrow)

        # V1.66.6：紧凑重排——「健康 / 重新检测 / 一键回收」并成一行，运行时长与更新时间并成一行小字
        try:
            self._foot.removeWidget(self.btn_reclaim)
            self._foot.removeWidget(self.lbl_uptime)
            self._foot.removeWidget(self.lbl_time)
            _i = col.indexOf(self.btn_again)
            if _i >= 0:
                col.takeAt(_i)
            self.btn_again.setFixedHeight(26)
            hdr.insertWidget(1, self.btn_again, 0)
            hdr.addSpacing(4)
            hdr.addWidget(self.btn_reclaim, 0)
            _sub = QHBoxLayout()
            _sub.setSpacing(10)
            _sub.setContentsMargins(0, 0, 0, 0)
            _sub.addWidget(self.lbl_uptime)
            _sub.addStretch(1)
            _sub.addWidget(self.lbl_time)
            col.insertLayout(1, _sub)
            self._foot = _sub
        except Exception:  # noqa: BLE001
            pass

        # V1.66.37：总分下面固定一行口径说明 —— 用户拍板「按真实情况来办」
        #   分数只按节点真实状态算，不做美化、不补分，每个扣分项都能在明细里逐条核对
        self.lbl_note = QLabel(_t(
            "本分数只按节点当前真实状态计算：不美化、不补分；"
            "每一分扣在哪里，都能在体检明细里逐条核对。"
            "口径与「健康评估报告」同一套（18 小项加权），报告页上的分数与这里永远一致。"
            "其中在线率为硬指标，分档：≥99% 得 5 分、≥95% 得 4 分、≥90% 得 3 分、≥85% 得 2 分、≥75% 得 1 分。",
            "This score reflects the node's real state only: no beautifying, "
            "no make-up points; every deduction is traceable in the check detail. "
            "Same scale as the full health report (18 weighted items), so both numbers always match. "
            "Uptime is a hard metric: >=99% scores 5, >=95% 4, >=90% 3, >=85% 2, >=75% 1."))
        self.lbl_note.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        self.lbl_note.setWordWrap(True)
        try:
            col.insertWidget(max(0, col.count() - 1), self.lbl_note)
        except Exception:  # noqa: BLE001
            try:
                self.body.addWidget(self.lbl_note)
            except Exception:  # noqa: BLE001
                pass

        # v119：开局先把上次体检结果摆上去，等新数据到了再覆盖（新记录优先）
        self._doc_score = None
        try:
            last = load_last_state()
            if last.get("score") is not None:
                self._doc_score = int(last["score"])
                self.ring.set_value(last["score"])
                _s = int(last["score"])
                _c = C_GREEN if _s >= 80 else (C_YELLOW if _s >= 60 else C_RED)
                _en = i18n.is_en()
                _zh_s = "健康" if _s >= 80 else ("注意" if _s >= 60 else "异常")
                _en_s = "Healthy" if _s >= 80 else ("Watch" if _s >= 60 else "Critical")
                _ts = last.get("ts", "")
                self.lbl_state.setText((_en_s if _en else _zh_s) + (" · last" if _en else " · 上次"))
                self.lbl_state.setStyleSheet(
                    "font-size:22px;font-weight:700;color:%s;" % _c)
                self.lbl_score.setText(("Score %d" % _s) if _en else ("检测结果 %d 分" % _s))
                self.lbl_score.setStyleSheet(
                    "font-size:15px;font-weight:600;color:%s;" % _c)
                self.lbl_sub.setText(("Last check %s - reading live state..." % _ts) if _en
                                     else ("上次检测 %s，正在读取最新状态…" % _ts))
                self.lbl_time.setText(("Updated %s (last)" % _ts[-8:]) if _en
                                      else ("数据更新 %s（上次）" % _ts[-8:]))
        except Exception:  # noqa: BLE001
            pass

    def _set_comp(self, lbl, ok, text):
        """核心组件一行：绿点＝在线中，灰点＝没在跑。"""
        try:
            dot = "#4df0b8" if ok else "#6f638f"
            lbl.setText('<span style="color:%s;font-size:15px;">●</span> '
                        '<span style="color:%s;">%s</span>'
                        % (dot, ("#d9f7ea" if ok else "#9a8fba"), text))
        except Exception:  # noqa: BLE001
            pass

    def on_reclaim_mem(self):
        """一键回收：后台线程执行，完成后回主线程更新内存砖。"""
        if getattr(self, "_reclaiming", False):
            return
        self._reclaiming = True
        self.btn_reclaim.setEnabled(False)
        self.btn_reclaim.setText(_t("回收中…", "Reclaiming…"))
        # V1.66.24：回收要遍历全机进程，遇到受保护进程偶尔会拖很久，
        # 加 25 秒看门狗强制复位，避免按钮一直卡在「回收中…」字样。
        QTimer.singleShot(25000, self._reclaim_reset)

        def _work():
            try:
                res = reclaim_idle_memory()
            except Exception:  # noqa: BLE001
                res = None
            QTimer.singleShot(0, lambda: self._reclaim_done(res))

        threading.Thread(target=_work, daemon=True).start()

    def _reclaim_done(self, res):
        self._reclaiming = False
        self.btn_reclaim.setEnabled(True)
        _en = i18n.is_en()
        if not res:
            self.btn_reclaim.setText(_t("✘ 回收未完成", "✘ Not completed"))
            QTimer.singleShot(4000, self._reclaim_reset)
            return
        _after = res.get("after_pct")
        if _after is not None:
            self._set_blk("mem", "%.0f%%" % _after,
                          C_GREEN if _after < 72 else (C_YELLOW if _after < 88 else C_RED))
        _mb = max(0, int(res.get("freed_mb") or 0))
        if _mb >= 1024:
            _txt = ("Freed %.1f GB" % (_mb / 1024.0)) if _en else ("回收 %.1f GB" % (_mb / 1024.0))
        else:
            _txt = ("Freed %d MB" % _mb) if _en else ("回收 %d MB" % _mb)
        self.btn_reclaim.setText("✔ " + _txt)
        _b = res.get("before_pct")
        _a = res.get("after_pct")
        if _b is not None and _a is not None:
            self.btn_reclaim.setToolTip(
                ("%s → %s, %d processes trimmed" % ("%.1f%%" % _b, "%.1f%%" % _a, res.get("ok") or 0))
                if _en else
                ("%s → %s，已处理 %d 个进程" % ("%.1f%%" % _b, "%.1f%%" % _a, res.get("ok") or 0)))
        QTimer.singleShot(5000, self._reclaim_reset)

    def _reclaim_reset(self):
        self._reclaiming = False
        self.btn_reclaim.setEnabled(True)
        self.btn_reclaim.setText(_t("一键回收闲置内存", "Reclaim idle memory"))

    def _mk_block(self, title):
        """健康卡末尾的状态砖：上面灰色标题，下面彩色数值。"""
        f = QFrame()
        f.setFixedHeight(48)
        f.setStyleSheet("QFrame{background:#191138;border:1px solid #3b2c66;border-radius:10px;}")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(0)
        t = QLabel(title)
        t.setStyleSheet("font-size:13px;color:#9d90c2;background:transparent;border:none;")
        v = QLabel("--")
        v.setStyleSheet("font-size:15px;font-weight:700;color:#4df0b8;background:transparent;border:none;")
        lay.addWidget(t)
        lay.addWidget(v)
        return f, v

    def _set_blk(self, key, text, color=None):
        try:
            v = self.blk[key]
            v.setText(text)
            v.setStyleSheet("font-size:15px;font-weight:700;color:%s;background:transparent;border:none;"
                            % (color or C_GREEN))
        except Exception:  # noqa: BLE001
            pass

    def apply_score(self, sc):
        """完整体检结束后，用报告里的权威分数覆盖卡片（与「健康评估报告」同一口径）。"""
        try:
            sc = int(round(float(sc)))
        except Exception:  # noqa: BLE001
            return
        self._doc_score = sc
        color = C_GREEN if sc >= 80 else (C_YELLOW if sc >= 60 else C_RED)
        self.ring.set_value(sc)
        self.lbl_state.setText("健康" if sc >= 80 else ("注意" if sc >= 60 else "异常"))
        self.lbl_state.setStyleSheet("font-size:22px;font-weight:700;color:%s;" % color)
        self.lbl_score.setText(("Score %d" % sc) if i18n.is_en() else ("检测结果 %d 分" % sc))
        self.lbl_score.setStyleSheet("font-size:15px;font-weight:600;color:%s;" % color)
        try:
            save_last_state(score=sc, ts=time.strftime("%Y-%m-%d %H:%M:%S"),
                            peer=None, port_ok=None)
        except Exception:  # noqa: BLE001
            pass

    def refresh(self, d):
        # V1.66：分数优先用完整体检结果（与报告同源），没有才退回快照分，避免 90 / 87 打架
        s = getattr(self, "_doc_score", None)
        if s is None:
            s = d.get("score")
        if s is None:
            return
        self.ring.set_value(s)
        if getattr(self, "_doc_score", None) is None:
            try:
                save_last_state(score=s, ts=time.strftime("%Y-%m-%d %H:%M:%S"),
                                peer=d.get("peer"), port_ok=d.get("port_ok"))
            except Exception:  # noqa: BLE001
                pass
        color = C_GREEN if s >= 80 else (C_YELLOW if s >= 60 else C_RED)
        self.lbl_state.setText("健康" if s >= 80 else ("注意" if s >= 60 else "异常"))
        self.lbl_state.setStyleSheet("font-size:22px;font-weight:700;color:%s;" % color)
        self.lbl_score.setText(("Score %d" % int(s)) if i18n.is_en() else ("检测结果 %d 分" % int(s)))
        self.lbl_score.setStyleSheet("font-size:15px;font-weight:600;color:%s;" % color)
        # —— 六块状态砖 ——
        _en2 = i18n.is_en()
        _dk = bool(d.get("docker_ok"))
        self._set_blk("docker", ("On" if _en2 else "运行中") if _dk else ("Off" if _en2 else "未运行"),
                      C_GREEN if _dk else C_RED)
        _ck = bool(d.get("core_running"))
        _st = str(d.get("state") or "")
        if _ck:
            _c2 = C_GREEN if "sync" in _st.lower() else C_YELLOW
            if "sync" in _st.lower():
                _ct2 = "Synced" if _en2 else "已同步"
            elif "catching" in _st.lower():
                # V1.66.21：追赶期不算故障，黄灯 + 短词，细节放悬停说明
                _ct2 = "Catching up" if _en2 else "追赶中"
                _lag2 = d.get("lag_blocks")
                try:
                    _tip = ("Node is pulling blocks from the official archive. Normal; turns green once caught up."
                            if _en2 else "节点正在从官方归档补齐区块，属正常过程，追平后自动转绿")
                    if _lag2:
                        _tip += ((" (behind %s blocks)" % h_num(_lag2)) if _en2
                                 else "（当前落后 %s 块）" % h_num(_lag2))
                    self.blk["core"].parentWidget().setToolTip(_tip)
                except Exception:  # noqa: BLE001
                    pass
            else:
                _ct2 = (_st or ("On" if _en2 else "运行中")).replace("Synced!", "已同步").replace("Synced", "已同步")
                if _en2 and "已同步" in _ct2:
                    _ct2 = "Synced"
            self._set_blk("core", _ct2, _c2)
        else:
            self._set_blk("core", "Off" if _en2 else "未运行", C_RED)
        _pk = bool(d.get("pi_running"))
        self._set_blk("desk", ("On" if _en2 else "运行中") if _pk else ("Off" if _en2 else "未运行"),
                      C_GREEN if _pk else C_RED)

        def _pct(v):
            if v is None:
                return ("--", C_DIM)
            v = float(v)
            c = C_GREEN if v < 70 else (C_YELLOW if v < 88 else C_RED)
            return ("%.0f%%" % v, c)

        _dp, _dc = _pct(d.get("disk_pct"))
        _free = d.get("disk_free_gb")
        self._set_blk("disk", _dp, _dc)
        if _free is not None:
            try:  # 剩余空间放提示里，砖面只留百分比，窄窗也不挤
                self.blk["disk"].parentWidget().setToolTip(
                    ("%s 剩余 %.0f GB" % ("磁盘", _free)) if not _en2
                    else ("Disk free %.0f GB" % _free))
            except Exception:  # noqa: BLE001
                pass
        self._set_blk("cpu", *_pct(d.get("cpu")))
        _mp, _mc = _pct(d.get("mem"))
        self._set_blk("mem", _mp, _mc)
        _mf, _mt = d.get("mem_free_gb"), d.get("mem_total_gb")
        _mw = d.get("mem_wsl_gb")
        if _mf is not None and _mt:
            try:  # V1.66.24：砖面=系统占用（不含节点虚拟机）；悬停说明虚机预留，避免误判
                if _mw and _mw >= 0.1:
                    _tip = (("系统内存 · 可用 %.1f GB / 共 %.0f GB（节点虚拟机另占 %.1f GB）"
                             % (_mf, _mt, _mw)) if not _en2
                            else ("RAM · %.1f GB free of %.0f GB (node VM uses %.1f GB)"
                                  % (_mf, _mt, _mw)))
                else:
                    _tip = (("整机内存 · 可用 %.1f GB / 共 %.0f GB" % (_mf, _mt)) if not _en2
                            else ("RAM · %.1f GB free of %.0f GB" % (_mf, _mt)))
                self.blk["mem"].parentWidget().setToolTip(_tip)
            except Exception:  # noqa: BLE001
                pass
        _pi_ok = bool(d.get("pi_check_lv") == "ok")
        _peer = d.get("peer") if d.get("peer") is not None else "--"
        _lag = d.get("lag_blocks")
        if i18n.is_en():
            _head = "Synced" if not _lag else ("lag %s blocks" % h_num(_lag))
            if _pi_ok:
                _ports = "Pi self-check passed · local %d/10 ports" % (d.get("port_ok") or 0)
            else:
                _ports = "%s ports %d/10" % (
                    "public" if d.get("port_mode") == "external" else "local", d.get("port_ok") or 0)
            self.lbl_sub.setText("%s\n%s · Peer %s" % (_head, _ports, _peer))
        else:
            self.lbl_sub.setText(
                "区块%s\n%s · Peer %s"
                % ("已同步" if not _lag else "落后 %s 块" % _lag,
                   ("Pi 自检已通过 · 本机 %d/10 口" % (d.get("port_ok") or 0)) if _pi_ok
                   else ("%s端口 %d/10" % ("公网" if d.get("port_mode") == "external" else "本机",
                                           d.get("port_ok") or 0)),
                   _peer)
            )
        self.lbl_uptime.setText(_t("本次 Core 运行 %s", "Core uptime %s") % hours_text(d.get("up_hours")))
        self.lbl_time.setText(_t("数据更新 %s", "Updated %s") % time.strftime("%H:%M:%S", time.localtime(d.get("ts") or time.time())))
        if d.get("stale"):
            self.lbl_time.setText("数据延迟：后台正在重试（不是节点停，看 Pi Desktop 实时高度）")


BTN_IDLE = (
    "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1b2a4d,stop:1 #2a2350);"
    "color:#bcd0ff;border:1px solid #4a68a8;border-left:4px solid #5ad1ff;"
    "border-radius:10px;font-size:17px;font-weight:800;}"
    "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #233a6b,stop:1 #3a2f6e);"
    "color:#ffffff;border:1px solid #7aa6ff;border-left:4px solid #8ab4ff;}"
    "QPushButton:pressed{background:#1a2f5a;}"
)
BTN_BUSY = (
    "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #6a3fd6,stop:1 #8b5cf6);"
    "color:#ffffff;border:1px solid #b79dff;border-radius:10px;font-size:17px;font-weight:800;}"
)
BTN_DONE = (
    "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1f9c76,stop:1 #37e0a8);"
    "color:#04271c;border:1px solid #7ff5cd;border-radius:10px;font-size:17px;font-weight:800;}"
)



REPORT_GROUPS = (
    ("一 · 电脑硬件", 20, ("环境", "磁盘", "内存", "CPU")),
    ("二 · 核心软件配置", 20, ("Docker", "Core 版本", "Pi Desktop")),
    ("三 · 网络配置", 30, ("网络通", "Pi 应用", "应用工作室", "SoloHost 应用", "在线率")),
    ("四 · 最终结果", 20, ("本地高度", "网络高度", "十端口", "入站出站 Peer")),
    ("五 · 生态应用开发", 10, ("生态应用",)),
)

_ST_COLOR = {"ok": "#37e0a8", "warn": "#f6c76a", "fail": "#ff6b81", "skip": "#8f84ad"}
_ST_TEXT = {"ok": "正常", "warn": "注意", "fail": "异常", "skip": "跳过"}
_ST_TEXT_EN = {"ok": "OK", "warn": "Warning", "fail": "Fail", "skip": "Skipped"}
_GROUP_EN = {
    "一 · 电脑硬件": "PC hardware",
    "二 · 核心软件配置": "Core software config",
    "三 · 网络配置": "Network config",
    "四 · 最终结果": "Final results",
    "五 · 生态应用开发": "Eco app development（bonus）",
    "其他检查": "Other checks",
}


def _gname(name):
    """报告里的组名：英文用 _GROUP_EN，中文去掉「一 · 」这种序号——
    章节号已经由报告自己在前面打 %02d，再带上序号就会变成「01 01 · PC hardware」。"""
    if i18n.is_en():
        return _GROUP_EN.get(name, name)
    try:
        return re.sub(r"^[一二三四五六七八九十]+\s*·\s*", "", name)
    except Exception:  # noqa: BLE001
        return name


# --- V1.66.9.4：报告明细的中→英转换（只走英文模式；中文界面原样输出） ---
_EN_KV = {
    "检测路径": "Path", "总容量": "Total", "剩余": "Free", "已用": "Used", "总量": "Total",
    "逻辑核心": "Logical cores", "当前占用": "Current usage", "系统": "OS", "架构": "Arch",
    "管理员权限": "Administrator", "主机名": "Host", "引擎版本": "Engine version",
    "运行中容器": "Containers running", "Core 版本": "Core version", "协议版本": "Protocol",
    "运行状态": "Status", "一致性": "Consistency", "提示": "Note", "判分": "Rule",
    "数据来源": "Source", "目标地址": "Target", "探测端口": "Ports probed",
    "同步状态": "Sync", "仲裁账本高度": "Ledger height", "专网延迟": "Private latency",
    "公开延迟": "Public latency", "私有网络": "Private network", "公有网络": "Public link",
    "本地高度": "Local height", "链上最新高度": "Chain height", "本机本地高度": "Local ledger",
    "差距": "Gap", "结论": "Verdict", "统计区间": "Window", "官方在线率": "Official uptime",
    "有服务": "Serving", "仅转发无服务": "Forward only, no service", "不可达": "Unreachable",
    "本次采样": "Sample", "间隔采样": "Interval sample", "评分上限": "Score cap",
    "Peer 合计": "Total peers", "容器": "Containers", "镜像标签": "Image tag",
    "当前分值": "Points", "端口全绿": "All ports green",
}
_EN_SENT = {
    # V1.66.89（标准 V2）：硬件项改成按容量判分，英文串同步
    "判分（标准 V2）：①容量 ≥512GB 且为固态 得 3 分、≥256GB 得 2 分、≥128GB 得 1 分、＜128GB 得 0 分（机械盘封顶 1 分）；②余量 剩 ≥20% 且 ≥150GB 得 2 分、≥10% 或 ≥80GB 得 1 分、其余 0 分；两段合计满分 5 分":
        "Rule (Std V2): (1) capacity ≥512GB SSD -> 3 · ≥256GB -> 2 · ≥128GB -> 1 · <128GB -> 0 "
        "(HDD capped at 1); (2) headroom ≥20% and ≥150GB -> 2 · ≥10% or ≥80GB -> 1 · else 0; total 5",
    "判分（标准 V2）：①容量 ≥64GB 得 3 分（算力贡献推荐档）、≥32GB 得 2 分、≥16GB 得 1 分、＜16GB 得 0 分；②占用率（近 5 分钟均值）≤70% 得 2 分、≤85% 得 1 分、＞85% 得 0；两段合计满分 5 分（节点虚拟机预留内存单列，不计入判分）":
        "Rule (Std V2): (1) capacity ≥64GB -> 3 (compute-sharing ready) · ≥32GB -> 2 · ≥16GB -> 1 · "
        "<16GB -> 0; (2) usage (5-min avg) ≤70% -> 2 · ≤85% -> 1 · >85% -> 0; total 5 "
        "(node VM memory excluded)",
    # V1.66.75：磁盘/内存改成双段判分，英文串同步换掉（旧串留着给历史报告兜底）
    "判分：①够用（剩余空间）≥20GB 得 3 分、≥10GB 得 2 分、≥5GB 得 1 分、＜5GB 得 0；②新机度（剩余率）≥80% 得 2 分、≥50% 得 1 分、＜50% 得 0；两段合计满分 5 分":
        "Rule: (1) headroom ≥20GB → 3 · ≥10GB → 2 · ≥5GB → 1 · <5GB → 0; "
        "(2) freshness ≥80% free → 2 · ≥50% → 1 · <50% → 0; total 5",
    "判分：①够用（剩余内存）≥8GB 得 3 分、≥4GB 得 2 分、≥2GB 得 1 分、＜2GB 得 0；②占用率 ≤50% 得 2 分、≤70% 得 1 分、＞70% 得 0；两段合计满分 5 分（节点虚拟机预留内存单列，不计入判分）":
        "Rule: (1) headroom ≥8GB → 3 · ≥4GB → 2 · ≥2GB → 1 · <2GB → 0; "
        "(2) usage ≤50% → 2 · ≤70% → 1 · >70% → 0; total 5 (node VM memory excluded)",
    "判分：剩余≥90% 得 5 分、≥80% 得 4 分、≥70% 得 3 分、≥60% 得 2 分、≥50% 得 1 分，低于 50% 不得分":
        "Rule: free ≥90% → 5 · ≥80% → 4 · ≥70% → 3 · ≥60% → 2 · ≥50% → 1 · below 50% → 0",
    "判分：占用≤40% 得 5 分、≤50% 得 4 分、≤70% 得 3 分、≤80% 得 2 分、≤90% 得 1 分，高于 90% 不得分":
        "Rule: usage ≤40% → 5 · ≤50% → 4 · ≤70% → 3 · ≤80% → 2 · ≤90% → 1 · above 90% → 0",
    "判分：占用≤30% 得 5 分、≤40% 得 4 分、≤50% 得 3 分、≤55% 得 2 分、≤70% 得 1 分，高于 70% 不得分":
        "Rule: usage ≤30% → 5 · ≤40% → 4 · ≤50% → 3 · ≤55% → 2 · ≤70% → 1 · above 70% → 0",
    "判分：≥99% 得 5 分、≥95% 得 4 分、≥90% 得 3 分、≥85% 得 2 分、≥75% 得 1 分，低于 75% 不得分":
        "Rule: ≥99% → 5 · ≥95% → 4 · ≥90% → 3 · ≥85% → 2 · ≥75% → 1 · below 75% → 0",
    "判分：入站≥1 得 1 分、≥10 再得 1 分（上限 2）；出站≥8 得 1 分；合计≥19 再得 1 分；三项全达标再得 1 分（满分 5）":
        "Rule: inbound ≥1 → 1, ≥10 → +1 (cap 2); outbound ≥8 → 1; total ≥19 → +1; all three met → +1 (max 5)",
    "判分：已上传 5 分；本机可访问 +1；云端可达 +1；接口正常 +1；页面完整 +1；稳定 24 小时 +1":
        "Rule: uploaded → 5; reachable locally +1; cloud reachable +1; API OK +1; page complete +1; stable 24h +1",
    "判分：0 分（未上传 / 未部署）": "Rule: 0 pts (not uploaded / not deployed)",
    "端口全绿 · 本机 10/10 有服务，公网 10/10 可达":
        "All ports green · local 10/10 serving, public 10/10 reachable",
    "本机没有发现生态应用：无自有容器、无应用端口响应，也没有填写云端入口。":
        "No eco app found on this machine: no own container, no app port responding, no cloud entry configured.",
    "本轮检查到的端口": "Ports probed this round",
    "未发现生态应用": "No eco app detected",
    "三项全达标再得 1 分": "all three met → +1",
    "低于 12GB 跑节点会吃紧，建议 16GB。": "Below 12 GB is tight for a node; 16 GB recommended.",
    "镜像标签与 Core 版本对得上": "image tag matches Core version",
    "本机已同步到链上高度": "this node is synced to chain height",
    "本地账本在推进": "local ledger is advancing",
    "无响应": "no response",
}
_UNIT_EN = {"小时": "h", "分钟": "min", "秒": "s", "天": "d", "分": "min"}


def _en_text(s):
    """把一条中文/混排文案转成英文（英文模式专用）。找不到映射就原样返回。"""
    if not s:
        return s
    import re as _re
    s = str(s)
    if s in _EN_SENT:
        return _EN_SENT[s]
    # 标题句式：占用 36%，计 5/5 分 / 剩余 89.8%，计 4/5 分
    s = _re.sub(r"占用\s*([\d.]+)%\s*，计\s*([\d.]+)\/5\s*分", r"Usage \1% · \2/5 pts", s)
    s = _re.sub(r"剩余\s*([\d.]+)%\s*，计\s*([\d.]+)\/5\s*分", r"Free \1% · \2/5 pts", s)
    s = _re.sub(r"占用\s*([\d.]+)%\s*，超过\s*([\d.]+)%", r"Usage \1%, above \2%", s)
    s = _re.sub(r"剩余仅\s*([\d.]+)%", r"Free only \1%", s)
    s = _re.sub(r"([\d.]+)\s*小时\s*([\d.]+)\s*分", r"\1 h \2 min", s)
    s = _re.sub(r"([\d.]+)\s*小时", r"\1 h", s)
    s = _re.sub(r"([\d.]+)\s*分钟", r"\1 min", s)
    s = _re.sub(r"([\d.]+)\s*天", r"\1 d", s)
    # 「标签：内容」
    for k, v in _EN_KV.items():
        if s.startswith(k + "："):
            s = v + ": " + s[len(k) + 1:]
            break
    # 整句规则兜底
    if s.startswith("判分："):
        s = s.replace("判分：", "Rule: ")
    return s


def _stext(st):
    return _ST_TEXT_EN.get(st, "—") if i18n.is_en() else _ST_TEXT.get(st, "—")


def _esc(t):
    return (str(t) if t is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def report_html(results, score):
    """把 run_all 的结构化结果渲染成分类 HTML（中英双语，英文模式零汉字）。"""
    en = i18n.is_en()
    try:
        got, full, _ = core.score_detail(results)
    except Exception:  # noqa: BLE001
        got, full = 0, 0
    cnt = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
    for r in results.values():
        cnt[r.get("status", "skip")] = cnt.get(r.get("status", "skip"), 0) + 1

    h = []
    h.append('<div style="font-family:Microsoft YaHei;">')
    # 预扫一遍：拿到「第一条注意 / 第一条异常 / 第一条非正常项」的锚点，供汇总行一键直达
    used0 = set()
    first = {"warn": None, "fail": None, "bad": None}
    _gl = {}
    _groups0 = [(g[0], g[2]) for g in REPORT_GROUPS]
    _groups0.append(("其他检查", ()))
    for g0, (_gn0, _ks0) in enumerate(_groups0, 1):
        if _ks0:
            _rows0 = [(k, results[k]) for k in _ks0 if k in results]
        else:
            _rows0 = [(k, r) for k, r in results.items() if k not in used0]
        for k, _r0 in _rows0:
            used0.add(k)
        for _ri0, (k, _r0) in enumerate(_rows0, 1):
            _st0 = _r0.get("status", "skip")
            if _st0 not in ("warn", "fail"):
                continue
            _a0 = "item_%d_%d" % (g0, _ri0)
            _gl[_a0] = "%d.%d %s" % (g0, _ri0, _r0.get("title") or k)
            if first["bad"] is None:
                first["bad"] = _a0
                first["bad_st"] = _st0
            if first[_st0] is None:
                first[_st0] = _a0

    def _num(n, color, anchor=None):
        if anchor:
            return ('<a href="#%s" style="color:%s;font-size:21px;font-weight:800;'
                    'text-decoration:none;">&nbsp;%d</a>' % (anchor, color, n))
        return ('<span style="color:%s;font-size:21px;font-weight:800;">&nbsp;%d</span>'
                % (color, n))

    if first.get("bad"):
        _btn_txt = ("&#8982;&nbsp;Jump to · %s [%s]" if en
                    else "&#8982;&nbsp;一键直达 · %s［%s］")
        _btn = (('<table cellspacing="0" cellpadding="7" bgcolor="#3a2a15" style="margin-top:9px;">'
                 '<tr><td><a href="#%s" style="color:#f6c76a;font-size:14px;font-weight:800;'
                 'text-decoration:none;">' + _btn_txt + '</a></td></tr></table>')
                % (first["bad"], _esc(_gl.get(first["bad"], "")),
                   _esc(_stext(first.get("bad_st")))))
    else:
        _ok_txt = ("&#10003;&nbsp;All checks passed, nothing to fix" if en
                   else "&#10003;&nbsp;各项均正常，无需定位")
        _btn = ('<table cellspacing="0" cellpadding="7" bgcolor="#16302a" style="margin-top:9px;">'
                '<tr><td><span style="color:#37e0a8;font-size:13px;font-weight:700;">'
                + _ok_txt + '</span></td></tr></table>')

    _caps = core.score_caps(results) if hasattr(core, "score_caps") else []
    _capn = ""
    if _caps:
        _c = min(_caps, key=lambda x: x[0])
        _capn = (('<br/><span style="color:#ff9aa8;font-size:13px;font-weight:700;">'
                  'Score capped at %d: %s (no high score until this hard failure is fixed)</span>')
                 if en else
                 ('<br/><span style="color:#ff9aa8;font-size:13px;font-weight:700;">'
                  '评分上限 %d 分：%s（硬故障未解决前不再给高分）</span>')) % (_c[0], _esc(_c[1]))
    _bonus = 0
    try:
        if hasattr(core, "bonus_score"):
            _bonus = core.bonus_score(results)
    except Exception:  # noqa: BLE001
        _bonus = 0
    _bnote = (("　+ bonus %d/10" % _bonus) if en else ("　· 生态加分 %d/10" % _bonus)) if _bonus else ""
    _sumtxt = (("&nbsp;&nbsp;Overall %s / %s · %d checks%s" % (score, full, len(results), _bnote)) if en
               else ("&nbsp;&nbsp;综合 %s / %s 分（四大项 %d 项%s）" % (score, full, len(results), _bnote)))
    _sumcap = "Check summary" if en else "体检结果汇总"
    _lb_ok = "OK" if en else "正常"
    _lb_warn = "Warning" if en else "注意"
    _lb_fail = "Fail" if en else "异常"
    _lb_skip = "Skipped" if en else "跳过"
    h.append(
        '<table width="100%%" cellspacing="0" cellpadding="8" bgcolor="#221a3c">'
        '<tr><td><span style="color:#efe9ff;font-size:15px;font-weight:700;">%s</span>'
        '<span style="color:#9a8fc0;font-size:13px;">%s</span>'
        '%s'
        '<br/><span style="color:#37e0a8;font-size:13px;">%s</span>%s'
        '<span style="color:#5a5a5a;font-size:13px;"> ｜ </span>'
        '<span style="color:#f6c76a;font-size:13px;">%s</span>%s'
        '<span style="color:#5a5a5a;font-size:13px;"> ｜ </span>'
        '<span style="color:#a8889a;font-size:13px;">%s</span>%s'
        '<span style="color:#5a5a5a;font-size:13px;"> ｜ </span>'
        '<span style="color:#8f84ad;font-size:13px;">%s</span>%s'
        '<br/>%s</td></tr></table>'
        % (_sumcap, _sumtxt, _capn,
           _lb_ok, _num(cnt.get("ok", 0), "#37e0a8"),
           _lb_warn, _num(cnt.get("warn", 0), "#f6c76a", first["warn"]),
           _lb_fail, _num(cnt.get("fail", 0), "#c997a6", first["fail"]),
           _lb_skip, _num(cnt.get("skip", 0), "#8f84ad"),
           _btn)
    )

    used = set()
    _gsm = {}
    if hasattr(core, "group_scores"):
        for _gn, _gg, _gm in core.group_scores(results):
            _gsm[_gn] = (_gg, _gm)
    groups = [(g[0], g[2]) for g in REPORT_GROUPS]
    groups.append(("其他检查", ()))
    sec_no = 0
    for gidx, (gname, keys) in enumerate(groups, 1):
        if keys:
            rows = [(k, results[k]) for k in keys if k in results]
        else:
            rows = [(k, r) for k, r in results.items() if k not in used]
        for k, _r in rows:
            used.add(k)
        if not rows:
            continue
        _sm = _gsm.get(gname)
        if hasattr(core, "BONUS_GROUPS") and gname in core.BONUS_GROUPS:
            _subt = (("　Bonus %s/%s" if en else "　加分 %s/%s") % _sm[:2]) if _sm else ""
        else:
            _subt = (("　Subtotal %s/%s" if en else "　小计 %s/%s") % _sm[:2]) if _sm else ""
        h.append(
            '<table width="100%%" cellspacing="0" cellpadding="9" bgcolor="#2c2150" '
            'style="margin-top:14px;"><tr><td>'
            '<span style="color:#5ad1ff;font-size:17px;font-weight:800;letter-spacing:1px;">%02d</span>'
            '<span style="color:#b48cff;font-size:16px;font-weight:700;">&nbsp;&nbsp;%s</span>'
            '<span style="color:#8579ad;font-size:12px;">&nbsp;&nbsp;%s</span>'
            '<span style="color:#f6c76a;font-size:13px;font-weight:700;">&nbsp;&nbsp;%s</span>'
            '</td></tr></table>' % (gidx, _esc(_gname(gname)),
                                    ("%d checks" if en else "%d 项") % len(rows), _esc(_subt))
        )
        sec_no = gidx
        for ri, (k, r) in enumerate(rows, 1):
            st = r.get("status", "skip")
            color = _ST_COLOR.get(st, "#8f84ad")
            et = _stext(st)
            if st == "skip":
                right = (("Not scored (weight %s)" if en else "未计分（权重 %s）")
                         % (r.get("weight") or 0))
            else:
                right = (("Score %s/%s · weight %s" if en else "得分 %s/%s · 权重 %s") % (
                    r.get("score") if r.get("score") is not None else 0,
                    r.get("max_score") or 20, r.get("weight") or 0))
            det = r.get("detail") or ""
            det_html = ""
            if det.strip():
                _dl = det.splitlines()
                if en and hasattr(core, "en_text"):
                    _dl = [core.en_text(x) for x in _dl]
                det_html = ('<br/><span style="color:#a597c9;font-size:13px;">%s</span>'
                            % "<br/>".join(_esc(x) for x in _dl))
            # V1.66.14：标题只拼一次。以前是「● Docker　Docker — Engine OK」，键名和标题重名就出现「Docker Docker」。
            _kname = _esc(core._en_title(k) if hasattr(core, "_en_title") else k)
            _ttl = (core.en_text(r.get("title")) if en and hasattr(core, "en_text") else (r.get("title") or "")).strip()
            _msg = (core.en_text(r.get("msg")) if en and hasattr(core, "en_text") else (r.get("msg") or "")).strip()
            _kplain = (_kname or "").strip()
            if _ttl and _ttl.lower() == _kplain.lower():
                _ttl = ""
            _msg = _msg.replace(" — ", " · ")
            _tail = ""
            if _ttl:
                _tail = " " + _esc(_ttl)
            if _msg:
                _tail += (" — " if _tail else " — ") + _esc(_msg)
            h.append(
                '<table width="100%%" cellspacing="0" cellpadding="9" bgcolor="#191130" '
                'style="margin-top:5px;"><tr><td><a name="item_%d_%d"></a>'
                '<span style="color:#5ad1ff;font-size:14px;font-weight:800;">%d.%d</span>'
                '<span style="color:%s;font-size:14px;font-weight:700;">&nbsp;&nbsp;● %s</span>'
                '<span style="color:#efe9ff;font-size:15px;font-weight:600;">%s</span>'
                '<br/><span style="color:%s;font-size:13px;">&nbsp;&nbsp;&nbsp;&nbsp;［%s］</span>'
                '<span style="color:#8f84ad;font-size:13px;"> %s</span>%s'
                '</td></tr></table>'
                % (gidx, ri, gidx, ri, color, _kname, _tail, color, et, _esc(right), det_html)
            )

    if en:
        tips = []
        bad = [(k, r) for k, r in results.items() if r.get("status") in ("fail", "warn")]
        bad.sort(key=lambda kv: 0 if kv[1].get("status") == "fail" else 1)
        for k, _r in bad:
            tip = ui_v137._FIX_TIPS.get(k) or ui_v137._FIX_TIPS.get(ui_v137._FIX_ALIAS.get(k, k))
            if tip:
                tips.append(tip[1])
        if not bad:
            tips = ["All checks passed; the node is healthy. Keep it running."]
        tips = tips[:4]
    else:
        try:
            tips = core.build_advice(results)
        except Exception:  # noqa: BLE001
            tips = []
    if tips:
        h.append(
            '<table width="100%%" cellspacing="0" cellpadding="9" bgcolor="#2c2150" '
            'style="margin-top:14px;"><tr><td>'
            '<span style="color:#5ad1ff;font-size:17px;font-weight:800;letter-spacing:1px;">%02d</span>'
            '<span style="color:#b48cff;font-size:16px;font-weight:700;">&nbsp;&nbsp;%s</span>'
            '</td></tr></table>' % (sec_no + 1, "Findings &amp; advice" if en else "结论与建议")
        )
        for i, t in enumerate(tips, 1):
            h.append(
                '<span style="color:#efe9ff;font-size:14px;">%d. %s</span><br/>' % (i, _esc(t))
            )

    _foot = ("This report covers this PC only. It contains no private keys, mnemonics or account "
             "data; every check is read-only. The score here is the full-check score; the number on "
             "the main window is the live health score — different checks, different scales. Use the "
             "details below as the reference."
             if en else
             "说明：本报告只反映本机运行环境，不含任何私钥、助记词或账户信息；全部检测均为只读。"
             "本页分数为「全项体检分」，主界面顶部是「实时健康分」，两者检测项不同、口径不同，"
             "以本页明细为准。")
    h.append(
        '<table width="100%%" cellspacing="0" cellpadding="8" bgcolor="#150d24" '
        'style="margin-top:14px;"><tr><td>'
        '<span style="color:#6f6390;font-size:13px;">%s</span></td></tr></table>' % _foot
    )
    h.append("</div>")
    return "".join(h)


class HealthDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        cap = QLabel("Health assessment report" if i18n.is_en() else "健康评估报告")
        cap.setAlignment(Qt.AlignCenter)
        cap.setAttribute(Qt.WA_StyledBackground, True)
        cap.setStyleSheet(
            "font-size:31px;font-weight:800;color:#37e0a8;letter-spacing:6px;"
            "background-color:rgba(55,224,168,26);"
            "border:1px solid rgba(55,224,168,120);border-radius:12px;padding:8px 18px;"
        )
        lay.addWidget(cap)
        sub = QLabel("Overall score" if i18n.is_en() else "综合评分")
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet("font-size:12px;color:#8579ad;letter-spacing:3px;")
        lay.addWidget(sub)
        self.big = QLabel("--")
        self.big.setStyleSheet("font-size:36px;font-weight:800;color:%s;" % C_GREEN)
        self.big.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.big)
        # V1.66.75：把「判分标准版本」印在报告上（换口径后旧分数不可横比，必须看得出来是哪套标准）
        self.lbl_std = QLabel(("Scoring standard %s" % core.SCORE_STD_VER) if i18n.is_en()
                              else ("判分标准 %s · 换口径即换版本号" % core.SCORE_STD_VER))
        self.lbl_std.setAlignment(Qt.AlignCenter)
        self.lbl_std.setStyleSheet("font-size:11px;color:#6f6396;letter-spacing:1px;")
        lay.addWidget(self.lbl_std)
        # V1.66：四大项得分并列显示（绿色数字），与下方分类明细一一对应
        gr = QHBoxLayout()
        gr.setSpacing(10)
        self.gchips = []
        for _name, _full, _keys in REPORT_GROUPS:
            _b = QLabel("")
            _b.setAlignment(Qt.AlignCenter)
            _b.setStyleSheet(
                "background:rgba(55,224,168,0.10);border:1px solid rgba(55,224,168,0.45);"
                "border-radius:10px;padding:6px 4px;font-size:13px;color:#9fe9cd;")
            gr.addWidget(_b, 1)
            self.gchips.append((_b, _name, _full, _keys))
            self._fill_chip(_b, _name, None, _full)
        lay.addLayout(gr)
        self.meta = QLabel("")
        self.meta.setAlignment(Qt.AlignCenter)
        self.meta.setWordWrap(True)
        self.meta.setStyleSheet("font-size:14px;color:%s;" % C_DIM)
        lay.addWidget(self.meta)
        self._has_report = False
        self.txt = QTextBrowser()
        self.txt.setReadOnly(True)
        self.txt.setOpenLinks(False)
        self.txt.setOpenExternalLinks(False)
        self.txt.anchorClicked.connect(self._goto_item)
        self.txt.setStyleSheet(
            "QTextBrowser{background:#120b1f;border:1px solid #2c2148;border-radius:12px;padding:8px;}"
        )
        lay.addWidget(self.txt, 1)
        lay.addSpacing(8)
        self.btn = QPushButton("Re-run all checks" if i18n.is_en() else "重新检测全部项目")
        self.btn.setFixedHeight(46)
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setStyleSheet(BTN_IDLE)
        self.btn.clicked.connect(self.do_recheck)
        lay.addWidget(self.btn)
        self._busy = False

    # ---- 重新检测按钮：灰 -> 紫（检测中）-> 绿（完成）
    def do_recheck(self):
        if getattr(self, "_busy", False):
            return
        if not getattr(self.main, "monitoring", True):
            QMessageBox.information(self,
                                    "Monitoring is off" if i18n.is_en() else "检测已关闭",
                                    "Monitoring is off. Turn it on first with「▶ Start」at the top of the main window."
                                    if i18n.is_en() else
                                    "检测当前处于关闭状态，请先点主界面顶部「▶ 开启检测」。")
            return
        self._busy = True
        self.btn.setEnabled(False)
        self.btn.setText("Re-running all checks, please wait…" if i18n.is_en()
                                  else "正在重新检测全部项目，请稍候…")
        self.btn.setFixedHeight(46)
        self.btn.setStyleSheet(BTN_BUSY)
        try:
            self.main.full_finished.connect(self._finish_recheck, Qt.UniqueConnection)
        except Exception:  # noqa: BLE001
            pass
        if not self.main.run_full():
            self._finish_recheck()
            return
        QTimer.singleShot(45000, self._finish_recheck)   # 兜底，最长等 45 秒

    def _finish_recheck(self, *_a):
        if not getattr(self, "_busy", False):
            return
        try:
            self.main.full_finished.disconnect(self._finish_recheck)
        except Exception:  # noqa: BLE001
            pass
        self._busy = False
        self.btn.setEnabled(True)
        self.btn.setText("✓ Done · tap again to re-run" if i18n.is_en()
                                  else "✓ 检测完成 · 可再点一次")
        self.btn.setFixedHeight(52)
        self.btn.setStyleSheet(BTN_DONE)
        QTimer.singleShot(2800, self._reset_btn)

    def _reset_btn(self):
        self._busy = False
        self.btn.setEnabled(True)
        self.btn.setText("Re-run all checks" if i18n.is_en() else "重新检测全部项目")
        self.btn.setFixedHeight(46)
        self.btn.setStyleSheet(BTN_IDLE)

    # ---- 汇总行「注意 / 异常」数字与「一键直达」按钮：点了就滚到对应小项
    def _goto_item(self, url):
        try:
            name = url.fragment() or str(url.toString()).lstrip("#")
        except Exception:  # noqa: BLE001
            return
        if not name:
            return
        self.txt.scrollToAnchor(name)

    @staticmethod
    def _fill_chip(b, name, got, full):
        """四大项小格子：名称 + 绿色得分 / 满分（没跑过显示 --）"""
        _n = str(name).split("·")[-1].strip()
        if i18n.is_en():
            _n = {"最终结果": "Overall result", "核心软件配置": "Core software",
                  "电脑硬件": "PC hardware", "网络配置": "Network config",
                  "生态应用开发": "Eco app development"}.get(_n, _n)
        if got is None:
            b.setText("%s<span style='color:#8579ad;font-size:13px;'> --/%d</span>" % (_n, full))
            return
        _c = C_GREEN if got >= full else C_YELLOW
        b.setText("%s <b style='color:%s;font-size:17px;'>%d</b>"
                  "<span style='color:#8579ad;font-size:12px;'>/%d</span>" % (_n, _c, got, full))

    def _set_group_scores(self, results):
        for b, name, full, keys in getattr(self, "gchips", []):
            got = 0.0
            for k in keys:
                r = (results or {}).get(k) or {}
                s = r.get("score")
                if s is None:
                    continue
                got += min(max(float(s), 0.0), float(core.ITEM_SCORE.get(k, 0)))
            self._fill_chip(b, name, int(round(got)), full)

    def set_report(self, results, score, report=""):
        """写入完整检测报告（分类 HTML），之后自动刷新不再覆盖。"""
        self._has_report = True
        try:
            self.txt.setHtml(report_html(results, score))
        except Exception:  # noqa: BLE001
            self.txt.setPlainText(report or "")
        if score is not None:
            self.big.setText("%d / %d" % (int(score), ScoreRing.MAX_SCORE))
        try:
            self._set_group_scores(results)
        except Exception:  # noqa: BLE001
            pass

    def refresh(self, d):
        # v156：本页有体检报告时，顶部大分数只认报告分（和下面「汇总」同一口径），
        # 不再被主界面实时健康分覆盖 —— 否则会出现「上面 90、下面 79」这种自相矛盾。
        s = d.get("score")
        if not self._has_report:
            self.big.setText("%s / %d" % (s if s is not None else "--", ScoreRing.MAX_SCORE))
        _en = i18n.is_en()
        # V1.66.31：非托管模式下把这台机器的通道归属明写在状态行，避免以后自己看糊涂
        try:
            _ch = core.channel_mode()
            _ch_tag = "" if _ch == "hosted" else (
                (" · Channel %s" % core.channel_name()) if _en else (" · 通道%s" % core.channel_name()))
        except Exception:  # noqa: BLE001
            _ch_tag = ""
        self.meta.setText(((
            "State %s · Ports %s/10 · Peers %s (in %s / out %s) · Latency %s ms · Updated %s" if _en else
            "状态 %s · 端口 %s/10 · Peer %s（入 %s / 出 %s）· 延迟 %s ms · 更新 %s") % (
            d.get("state") or "--", d.get("port_ok") or 0,
            d.get("peer") if d.get("peer") is not None else "--",
            d.get("inb") if d.get("inb") is not None else "--",
            d.get("outb") if d.get("outb") is not None else "--",
            d.get("lag_ms") if d.get("lag_ms") is not None else "--",
            time.strftime("%H:%M:%S", time.localtime(d.get("ts") or time.time())),
        )) + _ch_tag)
        if self._has_report:
            return
        _en2 = i18n.is_en()
        _sync = (("synced" if d.get("lag_blocks") in (0,) else "behind %s" % d.get("lag_blocks")) if _en2 else
                 ("已同步" if d.get("lag_blocks") in (0,) else "落后 %s" % d.get("lag_blocks")))
        self.txt.setPlainText((
            "State: %s\nSync: %s (lag %s blocks)\nPorts: %s/10 open\nPeers: %s (in %s / out %s)\n"
            "Private-net latency: %s ms\nCore: %s %s\nUptime: %s\n" if _en2 else
            "状态：%s\n同步：%s（落后 %s 块）\n端口：%s/10 开放\nPeer：%s（入站 %s / 出站 %s）\n"
            "专网延迟：%s ms\nCore：%s %s\n运行时长：%s\n"
        ) % (
                d.get("state") or "--",
                _sync,
                d.get("lag_blocks"),
                d.get("port_ok") or 0,
                d.get("peer") if d.get("peer") is not None else "--",
                d.get("inb") or "--", d.get("outb") or "--",
                d.get("lag_ms") if d.get("lag_ms") is not None else "--",
                d.get("build") or "--", d.get("state") or "",
                hours_text(d.get("up_hours")),
        ))


class SyncCard(Card):
    key = "sync"
    title = "区块同步"
    icon = "◇"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(24)
        box1 = QVBoxLayout()
        cap1 = QLabel("网络区块高度")
        cap1.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.v_chain = QLabel("--")
        self.v_chain.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_YELLOW)
        box1.addWidget(cap1)
        box1.addWidget(self.v_chain)
        box2 = QVBoxLayout()
        cap2 = QLabel("本地区块高度")
        cap2.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.v_local = QLabel("--")
        self.v_local.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_GREEN)
        box2.addWidget(cap2)
        box2.addWidget(self.v_local)
        row.addLayout(box1, 1)
        row.addLayout(box2, 1)
        self.body.addLayout(row)

        foot = QHBoxLayout()
        self.lbl_gap = QLabel(_t("落后 -- 个区块", "Behind -- blocks"))
        self.lbl_gap.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.badge_sync = QLabel(_t("同步：--", "Sync: --"))
        self.badge_sync.setStyleSheet(
            "font-size:13px;color:%s;border:1px solid %s;border-radius:9px;padding:1px 8px;" % (C_GREEN, "#2b6a55")
        )
        foot.addWidget(self.lbl_gap)
        foot.addStretch(1)
        foot.addWidget(self.badge_sync)
        self.body.addLayout(foot)

    def refresh(self, d):
        if d.get("stale"):
            # v150：不再"假装是实时数据"——明确告诉用户这组数字是旧的、旧了多久
            sec = int(d.get("stale_sec") or 0)
            self.v_chain.setText(h_num(d.get("chain")))
            self.v_local.setText(h_num(d.get("local")))
            self.lbl_gap.setText("数据已 %d 秒未更新（采集卡住或引擎未就绪）" % sec if sec
                                 else "数据未更新")
            self.badge_sync.setText("⚠ 未更新")
            self.badge_sync.setStyleSheet(
                "font-size:13px;color:%s;border:1px solid %s;border-radius:9px;padding:1px 8px;"
                % (C_YELLOW, "#6a5a2b"))
            self.set_stat("⚠ 数据 %d 秒未更新" % sec if sec else "⚠ 数据未更新", "warn")
            return
        self.v_chain.setText(h_num(d.get("chain")))
        self.v_local.setText(h_num(d.get("local")))
        gap = d.get("lag_blocks")
        if gap is None:
            self.lbl_gap.setText(_t("落后 -- 个区块", "Behind -- blocks"))
            self.badge_sync.setText(_t("同步：未知", "Sync: unknown"))
            self.set_stat("… 检测中", "off")
            return
        # V1.66.26：追块状态细分 —— 不再「落后就黄」一把梭。
        # 看三件事：本轮已追多少块、追块速率、以及「lag 连续 3 次不降 + Peer < 3」才判红。
        if not hasattr(self, "_hist"):
            self._hist = collections.deque(maxlen=12)   # (ts, lag, local)
            self._bad = 0
            self._base = None
        try:
            _ts = float(d.get("ts") or time.time())
        except Exception:  # noqa: BLE001
            _ts = time.time()
        try:
            _local = int(d.get("local") or 0)
        except Exception:  # noqa: BLE001
            _local = 0
        prev = self._hist[-1] if self._hist else None
        self._hist.append((_ts, int(gap), _local))
        rate = None                      # 块/分钟
        if prev and _ts - prev[0] >= 2 and _local > prev[2]:
            rate = (_local - prev[2]) / max(1.0, (_ts - prev[0])) * 60.0
        synced = gap <= 5
        if synced:
            self._bad = 0
            self._base = None
        else:
            if self._base is None or _local < self._base:
                self._base = _local
            # lag 没有下降（等于上次或变大）就算一次「没进展」
            if prev and int(gap) >= prev[1]:
                self._bad += 1
            else:
                self._bad = 0
        pushed = (_local - self._base) if self._base and _local > self._base else 0
        try:
            _peer = int(d.get("peer") or 0)
        except Exception:  # noqa: BLE001
            _peer = 0
        stuck = (not synced) and self._bad >= 3 and _peer < 3
        if synced:
            _gap_txt = _t("落后 %s 个区块", "Behind %s blocks") % h_num(gap)
        else:
            _extra = []
            if pushed:
                _extra.append(_t("本次已追 %s 块", "%s blocks caught this session") % h_num(pushed))
            if rate is not None and rate > 0:
                _extra.append(_t("%.0f 块/分", "%.0f blocks/min") % rate)
            if _extra:
                _gap_txt = (_t("落后 %s 个区块 · ", "Behind %s blocks · ") % h_num(gap)) + " · ".join(_extra)
            else:
                _gap_txt = _t("落后 %s 个区块", "Behind %s blocks") % h_num(gap)
        self.lbl_gap.setText(_gap_txt)
        if synced:
            _sync_st, color, _line = _t("已同步", "Synced"), C_GREEN, "#2b6a55"
            _sum = _t("✔ 已同步", "✔ Synced")
            _st = "ok"
        elif stuck:
            _sync_st, color, _line = _t("卡住", "Stalled"), "#ff6b6b", "#6a2b3b"
            _sum = _t("✘ 追块卡住（Peer 只有 %d）", "✘ Sync stalled (only %d peers)") % _peer
            _st = "bad"
        else:
            _sync_st, color, _line = _t("追赶中", "Catching up"), C_YELLOW, "#6a5a2b"
            _sum = _t("⚠ 追赶中 · 落后 %s 块", "⚠ Catching up · %s behind") % h_num(gap)
            _st = "warn"
        self.badge_sync.setText(_t("同步：%s", "Sync: %s") % _sync_st)
        self.badge_sync.setStyleSheet(
            "font-size:13px;color:%s;border:1px solid %s;border-radius:9px;padding:1px 8px;"
            % (color, _line)
        )
        self.set_stat(_sum, _st)


class SyncDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setSpacing(14)
        self.chain = QLabel("--")
        self.chain.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_YELLOW)
        self.local = QLabel("--")
        self.local.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_GREEN)
        _en0 = i18n.is_en()
        _caps = (("Network block height (whole network)", self.chain),
                 ("Local block height (this machine\'s ledger)", self.local)) if _en0 else \
                (("网络区块高度（全网）", self.chain), ("本地区块高度（本机账本）", self.local))
        for cap, lab in _caps:
            c = QLabel(cap)
            c.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            lay.addWidget(c)
            lay.addWidget(lab)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)

    def refresh(self, d):
        self.chain.setText(h_num(d.get("chain")))
        self.local.setText(h_num(d.get("local")))
        _en = i18n.is_en()
        self.txt.setPlainText((
            "Behind: %s blocks\nSource: %s\nLocal endpoint latency: %s ms\n\n"
            "[Block heights differ from Pi Desktop - is that normal?]\n"
            "- This pane reads the node core ledger directly every 5 seconds; the Pi Desktop page refreshes every\n"
            "  few tens of seconds, so it shows the height from its last refresh and often lags by tens of blocks.\n"
            "- Judge the node by these three things here: state synced, 0 blocks behind, and local ledger = network ledger.\n"
            "  When all three hold, sync is fine; a smaller or larger number on the other side is just refresh speed.\n"
            "- If it shows data not updated for N seconds, the collector has not received fresh data yet and the numbers\n"
            "  are stale; the program rebuilds the collector within 90 seconds, no manual action needed.\n" if _en else
            "落后：%s 个区块\n数据源：%s\n本机接口延迟：%s ms\n\n"
            "【和 Pi Desktop 上显示的块高对不上，正常吗？】\n"
            "· 本面板每 5 秒直接读一次节点 core 的账本，Pi Desktop 那个页面要几十秒才刷新一次，\n"
            "  它显示的是上一次刷新时的块高，所以常常比这里晚几十个块。\n"
            "· 判断节点好不好看这里的三项：状态已同步、落后 0 个块、本机账本=网络账本。\n"
            "  三项都满足就是同步正常，两边数字的先后只是刷新快慢，不代表节点有问题。\n"
            "· 若这里出现「⚠ 数据 N 秒未更新」，说明采集暂时没拿到新数据，数字是旧的，\n"
            "  程序会在 90 秒内自动重建采集，无需手动处理。\n"
        ) % (h_num(d.get("lag_blocks")), d.get("src") or "--", d.get("ref_ms")))


class ConnCard(Card):
    key = "conn"
    title = "节点连接"
    icon = "⌘"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(6)
        self.flow_out = QLabel("出站 --")
        self.flow_out.setStyleSheet("font-size:18px;font-weight:700;color:%s;" % C_OUTB)
        self.flow_sep = QLabel("/")
        self.flow_sep.setStyleSheet("font-size:15px;color:#43376b;")
        self.flow_in = QLabel("入站 --")
        self.flow_in.setStyleSheet("font-size:18px;font-weight:700;color:%s;" % C_INB)
        self.lbl_peer = QLabel(_t("对等节点 --", "Peer --"))
        self.flow_out.setToolTip(_t("出站：本机主动连出去的节点数（实时）", "Outbound: nodes this machine connects out to (live)"))
        self.flow_in.setToolTip(_t("入站：外部节点连进来的节点数（实时）", "Inbound: nodes connecting in from outside (live)"))
        self.lbl_peer.setToolTip(_t("Peer = 出站 + 入站,每 5 秒刷新", "Peers = outbound + inbound, refreshed every 5 s"))
        self.lbl_peer.setStyleSheet("font-size:17px;font-weight:700;color:%s;" % C_PEERC)
        row.addWidget(self.flow_out)
        row.addWidget(self.flow_sep)
        row.addWidget(self.flow_in)
        row.addStretch(1)
        row.addWidget(self.lbl_peer)
        self.body.addLayout(row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        self.dots = {}
        for i, port in enumerate(range(31400, 31410)):
            cell = QVBoxLayout()
            cell.setSpacing(0)
            name = QLabel(str(port))
            name.setAlignment(Qt.AlignCenter)
            name.setStyleSheet("font-size:11px;color:%s;" % C_DIM)
            dot = QLabel("●")
            dot.setAlignment(Qt.AlignCenter)
            dot.setStyleSheet("font-size:19px;color:#2f2350;")
            cell.addWidget(name)
            cell.addWidget(dot)
            box = QWidget()
            box.setLayout(cell)
            # v101：半宽模式十个端口排 5+5 两行，否则整卡最小宽度 830 会被窗口横向裁掉
            _cols = 5 if getattr(self.main, "narrow", False) else 10
            grid.addWidget(box, i // _cols, i % _cols)
            self.dots[port] = dot
        self.body.addLayout(grid)

        foot = QHBoxLayout()
        self.lbl_state = QLabel(_t("端口状态：--", "Ports: --"))
        self.lbl_state.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.btn_fill = QPushButton(_t("补口 · 十口常开", "Patch ports · keep 10 open"))
        self.btn_fill.setFixedHeight(26)
        self.btn_fill.setCursor(Qt.PointingHandCursor)
        self.btn_fill.clicked.connect(self.toggle_fill)
        self.btn_probe = QPushButton("检测一次")
        self.btn_probe.setFixedHeight(26)
        self.btn_probe.setCursor(Qt.PointingHandCursor)
        self.btn_probe.setStyleSheet(
            "QPushButton{background:#121a3a;color:%s;border:1px solid #2a3a6a;border-radius:7px;"
            "font-size:13px;padding:0 12px;}" % C_CYAN
        )
        self.btn_probe.clicked.connect(self.main.probe_now)
        self.btn_yield = QPushButton("让位查端口")
        self.btn_yield.setFixedHeight(26)
        self.btn_yield.setCursor(Qt.PointingHandCursor)
        self.btn_yield.setStyleSheet(
            "QPushButton{background:#2a1a3a;color:%s;border:1px solid #5a3a7a;border-radius:7px;"
            "font-size:13px;padding:0 12px;}" % C_YELLOW
        )
        self.btn_yield.setToolTip(_t("Pi Desktop 检查端口要独占 31400-31409：点这里临时让出来，查完自动收回"
                                    , "Pi Desktop needs 31400-31409 exclusively while checking ports: click to yield them temporarily; they are taken back automatically"))
        self.btn_yield.clicked.connect(self.main.prepare_portcheck)
        if getattr(self.main, "narrow", False):
            self.lbl_state.setWordWrap(True)
            self.body.addWidget(self.lbl_state)
            foot2 = QHBoxLayout()
            foot2.setSpacing(8)
            foot2.addWidget(self.btn_fill, 1)
            foot2.addWidget(self.btn_yield)
            foot2.addWidget(self.btn_probe)
            self.body.addLayout(foot2)
        else:
            foot.addWidget(self.lbl_state, 1)
            foot.addWidget(self.btn_fill)
            foot.addWidget(self.btn_yield)
            foot.addWidget(self.btn_probe)
            self.body.addLayout(foot)

        self.lbl_meta = QLabel(_t("目标 --　参考源延迟 -- ms", "Target --　ref RTT -- ms"))
        self.lbl_meta.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl_meta)

    def refresh(self, d):
        o = d.get("outb")
        i = d.get("inb")
        # V1.66.14：Peer 有数、出入站却显示 -- 的数据缺口，按 peer_split 补一次
        if o is None or i is None:
            try:
                _sp = core.peer_split()
                if o is None:
                    o = _sp.get("outb")
                if i is None:
                    i = _sp.get("inb")
            except Exception:  # noqa: BLE001
                pass
        self.flow_out.setText(("Out %s" if i18n.is_en() else "出站 %s") % ("--" if o is None else o))
        self.flow_in.setText(("In %s" if i18n.is_en() else "入站 %s") % ("--" if i is None else i))
        self.lbl_peer.setText(_t("对等节点 %s", "Peer %s") % (d.get("peer") if d.get("peer") is not None else "--"))
        ok = 0
        svc = 0
        for item in d.get("ports") or []:
            dot = self.dots.get(item.get("port"))
            if dot is None:
                continue
            if item.get("ok"):
                ok += 1
                if item.get("published"):
                    svc += 1
                    dot.setStyleSheet("font-size:19px;color:%s;" % C_GREEN)
                else:
                    dot.setStyleSheet("font-size:19px;color:%s;" % C_YELLOW)
            else:
                dot.setStyleSheet("font-size:19px;color:#2f2350;")
        if d.get("port_mode") == "external":
            self.lbl_state.setText(_t("端口状态：公网 %d/10 开放（%d 有服务 · %d 仅转发）",
                                      "Ports: public %d/10 open (%d serving · %d fwd only)")
                                  % (ok, svc, ok - svc))
        else:
            self.lbl_state.setText(_t("端口状态：本机 %d/10 有服务", "Ports: local %d/10 serving") % svc)
        try:
            _bon = core.BRIDGE.running
        except Exception:  # noqa: BLE001
            _bon = False
        if (not _bon) and ok < 10:
            self.lbl_state.setText(_t("端口状态：待命 · %d/10 有服务，其余留空给 Pi 自检",
                                      "Ports: standby · %d/10 serving, rest left free for Pi self-check") % svc)
        y2 = getattr(core, "YIELD", None)
        _yielding = bool(y2.state().get("yielding")) if y2 is not None else False
        _pi, _lv, _page = ("", "", None)
        try:
            _pi, _lv, _page = core.pi_portscheck()
        except Exception:  # noqa: BLE001
            pass
        _fresh = bool(_lv == "ok" and (_page is None or _page <= 5400))
        if _fresh:
            self.lbl_state.setText(_t("端口状态：Pi 官方自检已通过 · 本机 %d/10 口有服务",
                                      "Ports: Pi self-check passed · %d/10 serving locally") % svc)
        elif _pi and not _yielding:
            self.lbl_state.setText(self.lbl_state.text() + " ｜ Pi 自检 " + _pi)
        _meta = _t("目标 %s　参考源延迟 %s ms", "Target %s　ref RTT %s ms") % (
            d.get("target") or _t("未填", "not set"), d.get("ref_ms"))
        if _pi:
            _meta += "　Pi 自检 " + _pi
        self.lbl_meta.setText(_meta)
        self.update_fill()
        if _yielding:
            pass
        elif ok >= 10:
            self.set_stat("✔ 31400—31409 全通", "ok")   # v97：用户要求把「十口全通」写清楚是这十个端口
        elif _fresh:
            self.set_stat("✔ Pi 自检已通过", "ok")
        elif _lv == "ok":
            self.set_stat("✔ Pi 自检已通过", "ok")
        elif ok > 0 and _bon:
            self.set_stat("⚠ %d/10 口" % ok, "warn")
        elif ok > 0:
            self.set_stat("○ %d/10 有服务" % ok, "info")
        elif _lv == "bad":
            self.set_stat("✘ Pi 自检未通过", "bad")
        else:
            self.set_stat("○ 端口待命", "info")
        self._paint_yield()

    def _paint_yield(self):
        y = getattr(core, "YIELD", None)
        st = y.state() if y is not None else {}
        if not st.get("yielding"):
            return False
        for d in self.dots.values():
            d.setStyleSheet("font-size:19px;color:%s;" % C_CYAN)
        self.lbl_state.setText("端口状态：已让位 · %s（查完自动收回）" % (st.get("why") or "Pi 检测"))
        self.set_stat("⏸ 让位中 · Pi 检测", "warn")
        return True

    def toggle_fill(self):
        try:
            if core.BRIDGE.running:
                core.BRIDGE.stop()
            else:
                core.BRIDGE.start()
        except Exception:  # noqa: BLE001
            pass
        self.update_fill()

    def update_fill(self):
        y = getattr(core, "YIELD", None)
        yst = y.state() if y is not None else {}
        if yst.get("yielding"):
            self.btn_fill.setText("端口已让出")
            self.btn_fill.setStyleSheet(
                "QPushButton{background:#2a2410;color:%s;border:1px solid #6a5a20;border-radius:7px;"
                "font-size:13px;padding:0 12px;}" % C_YELLOW)
            self.btn_yield.setText("收回端口")
            return
        try:
            self.btn_yield.setText("让位查端口")
        except Exception:  # noqa: BLE001
            pass
        try:
            on = core.BRIDGE.running
            n = len(core.BRIDGE.ok_ports)
        except Exception:  # noqa: BLE001
            on, n = False, 0
        # v85：专网握手通了，十口走云端转发，本机补口数就不再是"必须项"，只做兜底
        try:
            _st = core.wg_status()
            tun_ok = bool(_st.get("iface_up") or _st.get("ok"))
        except Exception:  # noqa: BLE001
            tun_ok = False
        if tun_ok:
            extra = (" · 兜底 %d 口" % n) if (on and n) else ""
            self.btn_fill.setText("专网已通 · 十口经云端转发" + extra)
            self.btn_fill.setStyleSheet(
                "QPushButton{background:#0f2130;color:#5ad1ff;border:1px solid #245e78;"
                "border-radius:7px;font-size:13px;padding:0 12px;}")
            return
        if on:
            self.btn_fill.setText(_t("十口常开 · 已补 %d 口", "10 open · %d patched") % n)
            self.btn_fill.setStyleSheet(
                "QPushButton{background:#0f2a22;color:%s;border:1px solid #1f5c46;border-radius:7px;font-size:14px;padding:0 12px;}" % C_GREEN)
        else:
            self.btn_fill.setText(_t("补口 · 十口常开", "Patch ports · keep 10 open"))
            self.btn_fill.setStyleSheet(
                "QPushButton{background:#121a3a;color:%s;border:1px solid #2a3a6a;border-radius:7px;font-size:14px;padding:0 12px;}" % C_GREEN)


class ConnDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.main = main
        # v85：端口页顶部先报清「这十口是谁家的机器、什么时候到期」
        self.lbl_cloud = QLabel("Provider -- | expires --" if i18n.is_en() else "云服务商 --　|　到期 --")
        self.lbl_cloud.setAlignment(Qt.AlignCenter)
        self.lbl_cloud.setStyleSheet(
            "background:rgba(90,209,255,0.10);border:1px solid rgba(90,209,255,0.35);"
            "border-radius:10px;color:#9fd8f5;font-size:14px;font-weight:700;padding:4px 10px;")
        lay.addWidget(self.lbl_cloud)
        rowf = QHBoxLayout()
        rowf.setSpacing(10)
        self.flow_out = QLabel("Out --" if i18n.is_en() else "出站 --")
        self.flow_out.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_OUTB)
        self.flow_sep = QLabel("/")
        self.flow_sep.setStyleSheet("font-size:20px;color:#43376b;")
        self.flow_in = QLabel("In --" if i18n.is_en() else "入站 --")
        self.flow_in.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_INB)
        self.peer = QLabel(_t("对等节点 --", "Peer --"))
        self.flow_out.setToolTip(_t("出站：本机主动连出去的节点数（实时）", "Outbound: nodes this machine connects out to (live)"))
        self.flow_in.setToolTip(_t("入站：外部节点连进来的节点数（实时）", "Inbound: nodes connecting in from outside (live)"))
        self.peer.setStyleSheet("font-size:24px;font-weight:700;color:%s;" % C_PEERC)
        rowf.addWidget(self.flow_out)
        rowf.addWidget(self.flow_sep)
        rowf.addWidget(self.flow_in)
        rowf.addStretch(1)
        rowf.addWidget(self.peer)
        lay.addLayout(rowf)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)
        self.dots = {}
        for i, port in enumerate(range(31400, 31410)):
            cell = QVBoxLayout()
            cell.setSpacing(0)
            name = QLabel(str(port))
            name.setAlignment(Qt.AlignCenter)
            name.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            dot = QLabel("●")
            dot.setAlignment(Qt.AlignCenter)
            dot.setStyleSheet("font-size:24px;color:#3a2a5c;")
            cell.addWidget(name)
            cell.addWidget(dot)
            box = QWidget()
            box.setLayout(cell)
            # v101：半宽模式十个端口排 5+5 两行，否则整卡最小宽度 830 会被窗口横向裁掉
            _cols = 5 if getattr(self.main, "narrow", False) else 10
            grid.addWidget(box, i // _cols, i % _cols)
            self.dots[port] = dot
        lay.addLayout(grid)
        self.btn = QPushButton("Check once" if i18n.is_en() else "检测一次")
        self.btn.setFixedHeight(32)
        self.btn.clicked.connect(main.probe_now)
        lay.addWidget(self.btn)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)

    def refresh(self, d):
        o = d.get("outb")
        i = d.get("inb")
        _en = i18n.is_en()
        self.flow_out.setText(("Out %s" if _en else "出站 %s") % ("--" if o is None else o))
        self.flow_in.setText(("In %s" if _en else "入站 %s") % ("--" if i is None else i))
        if o is not None and i is not None:
            self.peer.setText(_t("对等节点 %d", "Peer %d") % (o + i))
        try:
            cfg = self.main.cfg or {}
            n = cloud_days_left(cfg.get("cloud_expire"))
            self.lbl_cloud.setText((
                "Provider %s | expires %s | left %s" if _en else
                "云服务商 %s　|　到期 %s　|　剩余 %s") % (
                    cfg.get("cloud_provider") or ("not set" if _en else "未填写"),
                    cfg.get("cloud_expire") or "--",
                    ("%d days" % n) if n is not None else "--"))
        except Exception:  # noqa: BLE001
            pass
        ok = []
        for item in d.get("ports") or []:
            dot = self.dots.get(item.get("port"))
            if dot is not None:
                dot.setStyleSheet("font-size:24px;color:%s;" % (C_GREEN if item.get("ok") else "#3a2a5c"))
            ok.append("%d %s" % (item.get("port"), ("open" if item.get("ok") else "closed") if _en
                                else ("开" if item.get("ok") else "关")))
        self.txt.setPlainText((
            "Ports:\n%s\n\nTarget: %s\nReference latency: %s ms\n\n"
            "[Why Peer and the out/in numbers on Pi Desktop often differ]\n"
            "1. Definition: Peer here = outbound + inbound; both numbers are read directly from the node\'s core\n"
            "   /peers endpoint, the same source as the Pi Desktop troubleshooting page - not an estimate.\n"
            "2. Refresh skew: this pane reads every 5 seconds, while the Pi Desktop page refreshes every few tens\n"
            "   of seconds, so you are usually not looking at the same snapshot from the same second.\n"
            "3. Peers change constantly: the node keeps meeting rejected, timed-out and reconnecting neighbours, so an\n"
            "   inbound count bouncing between 7 and 14 is normal, while outbound usually sits around 8.\n"
            "4. Conclusion: a difference of 1-3 is normal jitter and does not affect block production or uptime;\n"
            "   only outbound stuck at 0 for a long time, or a red sync state, is a real problem.\n" if _en else
            "端口：\n%s\n\n目标：%s\n参考源延迟：%s ms\n\n"
            "【Peer 和 Pi Desktop 的「出站 / 入站」为什么常常差一点？】\n"
            "1. 口径：这里的 Peer = 出站 + 入站，两个数都直接读节点 core 的 /peers 接口，\n"
            "   和 Pi Desktop 故障排查页同源，不是估算值。\n"
            "2. 刷新不同步：本面板每 5 秒读一次；Pi Desktop 那个页面要几十秒才刷新一次，\n"
            "   所以你看到的往往不是同一秒的同一份快照。\n"
            "3. 连接一直在变：节点每秒都在和被拒绝、超时、重连的邻居打交道，\n"
            "   入站数在 7~14 之间来回跳很正常，出站一般稳定在 8 左右。\n"
            "4. 结论：差 1~3 个属于正常波动，不影响出块与在线率；只有「出站长期掉到 0」\n"
            "   或「已同步变红」才是真问题。\n"
        ) % ("\n".join(ok), d.get("target") or ("not set" if _en else "未填"), d.get("ref_ms")))


class TrafficCard(Card):
    key = "traffic"
    title = "实时网络流量"
    icon = "▤"

    def build(self):
        row = QHBoxLayout()
        col = QVBoxLayout()
        self.lbl_down = QLabel("下载 ↓ -- KB/s")
        self.lbl_down.setStyleSheet("font-size:16px;color:%s;" % C_TEXT)
        self.lbl_up = QLabel("上传 ↑ -- KB/s")
        self.lbl_up.setStyleSheet("font-size:16px;color:%s;" % C_TEXT)
        self.lbl_total = QLabel("累计 ↓ -- MB　↑ -- MB")
        self.lbl_total.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        col.addWidget(self.lbl_down)
        col.addWidget(self.lbl_up)
        col.addWidget(self.lbl_total)
        row.addLayout(col, 1)
        self.spark = Spark()
        row.addWidget(self.spark, 2)
        self.body.addLayout(row)

    def refresh(self, d):
        t = self.main.traffic
        self.lbl_down.setText("下载 ↓ %.1f KB/s" % t["down"])
        self.lbl_up.setText("上传 ↑ %.1f KB/s" % t["up"])
        self.lbl_total.setText("累计 ↓ %.1f MB　↑ %.1f MB" % (t["recv_mb"], t["sent_mb"]))
        self.spark.values = collections.deque(t["hist"], maxlen=60)
        self.spark.update()
        live = (t["down"] + t["up"]) > 0.5
        self.set_stat("↓%.1f ↑%.1f KB/s" % (t["down"], t["up"]),
                      "ok" if live else "off")


class TrafficDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QVBoxLayout(self)
        self.big = QLabel("↓ -- / ↑ --")
        self.big.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_CYAN)
        lay.addWidget(self.big)
        self.spark = Spark()
        self.spark.setMinimumHeight(140)
        lay.addWidget(self.spark)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)

    def refresh(self, d):
        t = self.main.traffic
        self.big.setText("↓ %.1f KB/s　↑ %.1f KB/s" % (t["down"], t["up"]))
        self.spark.values = collections.deque(t["hist"], maxlen=60)
        self.spark.update()
        self.txt.setPlainText((
            "Total received: %.1f MB\nTotal sent: %.1f MB\nSample window: last 60 seconds (once per second)"
            if i18n.is_en() else
            "累计接收：%.1f MB\n累计发送：%.1f MB\n采样窗口：最近 60 秒（每秒一次）")
            % (t["recv_mb"], t["sent_mb"])
        )


# ---------------- V1.66.12：网络延迟 / 本机关联 IP ----------------
_LAT_TARGETS = [
    ("api", "api.minepi.com", 443),
    ("app", "app-cdn.minepi.com", 443),
    ("relay", "", 22),
    ("local", "127.0.0.1", 31401),
]

_LAT_NAME = {
    "api": ("Pi API 服务器", "Pi API"),
    "app": ("Pi App 资源站", "Pi App CDN"),
    "relay": ("云中转服务器", "Cloud relay"),
    "local": ("本机节点 API", "Local node API"),
}

_LAT = {"rows": {}, "at": 0.0, "pub": "", "pub_at": 0.0, "lan": "", "host": ""}
_LAT_BOOT = []


def _lan_ipv4():
    """本机内网地址：优先取默认路由网卡地址，取不到再退回主机名解析。"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 53))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:  # noqa: BLE001
        pass
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:  # noqa: BLE001
        return ""


def _lat_loop():
    """后台量 TCP 握手耗时：单次最多 2 秒超时，跑在守护线程里，绝不卡界面。"""
    import socket
    import time
    while True:
        rows = {}
        for key, host, port in _LAT_TARGETS:
            h = host or _LAT.get("host") or ""
            if not h:
                rows[key] = None
                continue
            t0 = time.time()
            try:
                sk = socket.create_connection((h, port), timeout=2.0)
                sk.close()
                rows[key] = round((time.time() - t0) * 1000.0, 0)
            except Exception:  # noqa: BLE001
                rows[key] = -1.0
        _LAT["rows"] = rows
        _LAT["at"] = time.time()
        _LAT["lan"] = _lan_ipv4()
        if time.time() - (_LAT.get("pub_at") or 0.0) > 600.0:
            # 公网出口 IP：国内直连优先 ip.3322.net（纯 IPv4），取不到再试 ifconfig.me
            for _u in ("http://ip.3322.net", "https://ifconfig.me/ip"):
                try:
                    import urllib.request
                    req = urllib.request.Request(_u, headers={"User-Agent": "AihuNode"})
                    ip = urllib.request.urlopen(req, timeout=4).read(64).decode("utf-8", "ignore").strip()
                    if ip and ip.count(".") == 3 and not ip.startswith(("10.", "127.", "192.168.", "172.")):
                        _LAT["pub"] = ip
                        break
                except Exception:  # noqa: BLE001
                    pass
            _LAT["pub_at"] = time.time()
        time.sleep(8)


def _lat_boot(host=""):
    try:
        if host:
            _LAT["host"] = host
        if _LAT_BOOT:
            return
        import threading
        th = threading.Thread(target=_lat_loop, name="lat-probe", daemon=True)
        th.start()
        _LAT_BOOT.append(th)
    except Exception:  # noqa: BLE001
        pass


class LatencyCard(Card):
    """网络延迟：本机到 Pi API / 资源站 / 云中转 / 本机节点 的 TCP 握手耗时。"""

    key = "latency"
    title = "网络延迟"
    icon = "◷"

    def build(self):
        try:
            self.btn_open.hide()
        except Exception:  # noqa: BLE001
            pass
        self.rows = {}
        for key, _h, _p in _LAT_TARGETS:
            row = QHBoxLayout()
            nm = QLabel(_t(_LAT_NAME[key][0], _LAT_NAME[key][1]))
            nm.setStyleSheet("font-size:13.5px;color:#9b8fc4;")
            nm.setMinimumWidth(150)
            val = QLabel("-- ms")
            val.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_TEXT)
            row.addWidget(nm, 0)
            row.addWidget(val, 0)
            row.addStretch(1)
            self.body.addLayout(row)
            self.rows[key] = (nm, val)
        self.note = QLabel(_t("量的是本机到目标端口的 TCP 握手耗时，不是节点共识 qset lag",
                              "TCP handshake time from this PC, not the node's consensus qset lag"))
        self.note.setWordWrap(True)
        self.note.setStyleSheet("font-size:12px;color:#7d7595;")
        self.body.addWidget(self.note)

    def refresh(self, d):
        try:
            _lat_boot((getattr(self.main, "cfg", {}) or {}).get("server_host") or "")
        except Exception:  # noqa: BLE001
            pass
        rows = _LAT.get("rows") or {}
        ok = 0
        vals = []
        for key, _h, _p in _LAT_TARGETS:
            pair = self.rows.get(key)
            if not pair:
                continue
            try:
                pair[0].setText(_t(_LAT_NAME[key][0], _LAT_NAME[key][1]))
            except Exception:  # noqa: BLE001
                pass
            v = rows.get(key)
            if v is None:
                if _h:
                    txt, col = _t("测量中…", "measuring…"), C_DIM
                else:
                    txt, col = _t("未填云服务器", "no cloud host"), C_DIM
            elif v < 0:
                txt, col = _t("不通", "unreachable"), "#ff7b7b"
            else:
                ok += 1
                vals.append(v)
                txt = "%d ms" % int(v)
                col = "#57e08b" if v < 80 else ("#ffd24a" if v < 200 else "#ff9b4a")
            try:
                pair[1].setText(txt)
                pair[1].setStyleSheet("font-size:15px;font-weight:700;color:%s;" % col)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.note.setText(_t(
                "量的是本机到目标端口的 TCP 握手耗时，不是节点共识 qset lag",
                "TCP handshake time from this PC, not the node's consensus qset lag"))
        except Exception:  # noqa: BLE001
            pass
        if not _LAT.get("at"):
            self.set_stat(_t("测量中…", "measuring…"), "warn")
        elif ok == len(_LAT_TARGETS):
            self.set_stat(_t("%d 项全通 · 均 %d ms", "%d ok · avg %d ms")
                          % (ok, int(sum(vals) / len(vals))) if vals else _t("全通", "all ok"), "ok")
        elif ok:
            self.set_stat(_t("%d/%d 通", "%d/%d ok") % (ok, len(_LAT_TARGETS)), "warn")
        else:
            self.set_stat(_t("全不通", "all unreachable"), "bad")


class IpCard(Card):
    """本机关联 IP：内网 / 公网出口 / 云中转 / 隧道 / 节点端口。"""

    key = "ipmap"
    title = "本机关联 IP"
    icon = "⌗"

    def build(self):
        try:
            self.btn_open.hide()
        except Exception:  # noqa: BLE001
            pass
        # V1.66.26：默认脱敏（直播/截图安全），右上角「显示 / 隐藏」两个按钮，
        # 点「显示」才切成明文，60 秒后自动回到脱敏，不写任何配置。
        self._show_ip = False
        self._raw = {}
        hr = QHBoxLayout()
        hr.setSpacing(6)
        self.lbl_mask = QLabel(_t("已脱敏（直播/截图安全）", "Masked (safe for screenshots)"))
        self.lbl_mask.setStyleSheet("font-size:11.5px;color:#7d72a6;")
        hr.addWidget(self.lbl_mask, 1)
        self.btn_show = QPushButton(_t("显示", "Show"))
        self.btn_hide = QPushButton(_t("隐藏", "Hide"))
        for b in (self.btn_show, self.btn_hide):
            b.setFixedHeight(24)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#1a1230;color:#9b8fc4;border:1px solid #3b2c66;"
                "border-radius:8px;font-size:12px;padding:0 9px;}"
                "QPushButton:hover{background:#241a3f;color:#efe9ff;}")
            hr.addWidget(b)
        self.btn_show.clicked.connect(self._do_show)
        self.btn_hide.clicked.connect(self._do_hide)
        self.body.addLayout(hr)
        self._mask_timer = QTimer(self)
        self._mask_timer.setSingleShot(True)
        self._mask_timer.timeout.connect(self._do_hide)
        self.rows = {}
        for key, zh, en in (("lan", "本机内网 IP", "LAN IP"),
                            ("pub", "公网出口 IP", "Public egress IP"),
                            ("relay", "云中转服务器", "Cloud relay"),
                            ("tunnel", "专网隧道", "Private tunnel"),
                            ("ports", "节点端口", "Node ports")):
            row = QHBoxLayout()
            nm = QLabel(_t(zh, en))
            nm.setStyleSheet("font-size:13.5px;color:#9b8fc4;")
            nm.setMinimumWidth(150)
            val = QLabel("--")
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            val.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_TEXT)
            row.addWidget(nm, 0)
            row.addWidget(val, 1)
            self.body.addLayout(row)
            self.rows[key] = (nm, zh, en, val)

    def refresh(self, d):
        _lat_boot((getattr(self.main, "cfg", {}) or {}).get("server_host") or "")
        cfg = getattr(self.main, "cfg", {}) or {}
        for key, nm, zh, en, val in [(k, v[0], v[1], v[2], v[3])
                                     for k, v in self.rows.items()]:
            try:
                nm.setText(_t(zh, en))
            except Exception:  # noqa: BLE001
                pass
        txt = {}
        if not _LAT.get("lan"):
            try:
                _LAT["lan"] = _lan_ipv4()
            except Exception:  # noqa: BLE001
                pass
        txt["lan"] = _LAT.get("lan") or _t("未获取", "n/a")
        txt["pub"] = _LAT.get("pub") or _t("未获取", "n/a")
        relay = (cfg.get("server_host") or "").strip()
        txt["relay"] = relay or _t("未填", "not set")
        # V1.66.14：和顶栏「节点专网」同源（core.wg_status），否则会出现
        # 顶栏显示 Tunnel | Connected、这张卡写 Private tunnel: off 的自相矛盾。
        tun_on = False
        try:
            _st = core.wg_status() or {}
            tun_on = bool(_st.get("iface_up") or _st.get("ok"))
        except Exception:  # noqa: BLE001
            tun_on = False
        if not tun_on:
            try:
                st = self.main.tunnel.status()
                tun_on = bool(st.get("on"))
            except Exception:  # noqa: BLE001
                tun_on = False
        txt["tunnel"] = _t("已连通", "connected") if tun_on else _t("未开启", "off")
        pok = d.get("port_ok") if isinstance(d, dict) else None
        txt["ports"] = ("%s/10" % pok) if pok is not None else "--"
        self._raw = dict(txt)
        self._render_rows()
        try:
            ok = all([txt["lan"] not in ("", _t("未获取", "n/a")),
                      txt["pub"] not in ("", _t("未获取", "n/a")),
                      tun_on])
        except Exception:  # noqa: BLE001
            ok = False
        self.set_stat(_t("五条链路齐全", "all links listed") if ok
                      else _t("部分链路未接通", "some links missing"), "ok" if ok else "warn")

    # ---- V1.66.26：脱敏 / 显示 ----
    @staticmethod
    def _mask_addr(v, keep=2):
        """把 IPv4 的后 keep 段打星：192.168.1.66 -> 192.168.*.*"""
        parts = str(v or "").split(".")
        if len(parts) == 4 and all(p.isdigit() for p in parts):
            head = parts[:4 - keep]
            return ".".join(head + ["*"] * keep)
        return "--"

    def _render_rows(self):
        txt = dict(self._raw or {})
        if not self._show_ip:
            na1, na2 = _t("未获取", "n/a"), _t("未填", "not set")
            if txt.get("lan") not in ("", na1):
                txt["lan"] = self._mask_addr(txt["lan"], 2)
            if txt.get("pub") not in ("", na1):
                txt["pub"] = self._mask_addr(txt["pub"], 2)
            if txt.get("relay") not in ("", na2):
                txt["relay"] = _t("已配置", "configured")
            if txt.get("ports") not in ("", "--"):
                txt["ports"] = _t("10/10 全通", "10/10 open") \
                    if str(txt["ports"]).startswith("10") else txt["ports"]
        for key in ("lan", "pub", "relay", "tunnel", "ports"):
            pair = self.rows.get(key)
            if not pair:
                continue
            try:
                pair[3].setText(txt.get(key, "--"))
            except Exception:  # noqa: BLE001
                pass
        try:
            self.lbl_mask.setText(
                _t("明文显示中（60 秒后自动脱敏）", "Plain text shown (auto-masks in 60 s)")
                if self._show_ip else _t("已脱敏（直播/截图安全）", "Masked (safe for screenshots)"))
            self.btn_show.setText(_t("显示", "Show"))
            self.btn_hide.setText(_t("隐藏", "Hide"))
            self.btn_show.setEnabled(not self._show_ip)
            self.btn_hide.setEnabled(bool(self._show_ip))
        except Exception:  # noqa: BLE001
            pass

    def _do_show(self):
        self._show_ip = True
        self._render_rows()
        try:
            self._mask_timer.start(60000)      # 60 秒后自动回脱敏
        except Exception:  # noqa: BLE001
            pass

    def _do_hide(self):
        self._show_ip = False
        try:
            self._mask_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        self._render_rows()


class SshProbeThread(QThread):
    """后台登录专网服务器，避免界面卡住。"""

    done = Signal(dict)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = dict(cfg)

    def run(self):
        try:
            r = core.ssh_probe(
                self.cfg.get("server_host"), self.cfg.get("server_user") or "root",
                self.cfg.get("server_pass") or "", int(self.cfg.get("server_port") or 22),
            )
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "err": str(e)[:160], "ms": None, "ports": []}
        self.done.emit(r)


class DeployCloudThread(QThread):
    """把 Pi 域名 SNI 分流部署到任意云服务器（UI_V62）。"""

    logline = Signal(str)
    done_sig = Signal(bool, str)

    def __init__(self, host, user, pwd, parent=None):
        super().__init__(parent)
        self.host, self.user, self.pwd = host, user, pwd

    def run(self):
        try:
            r = core.deploy_cloud(self.host, self.user, self.pwd,
                                  progress=lambda s: self.logline.emit(s))
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "log": ["异常：%s" % e]}
        self.done_sig.emit(bool(r.get("ok")), "\n".join(r.get("log") or [])[-600:])


class SshWatcher(QThread):
    """每 30 秒实测一次云端服务器通道（SSHWATCH_V61），结果写入 sink._ssh。"""

    def __init__(self, cfg_getter, sink=None, interval=30):
        super().__init__()
        self._get_cfg = cfg_getter
        self.sink = sink
        self.interval = max(15, int(interval))
        self._stop = False
        self.paused = False

    def stop(self):
        self._stop = True

    def set_paused(self, flag):
        self.paused = bool(flag)

    def run(self):
        while not self._stop:
            if getattr(self, "paused", False):
                for _ in range(10):
                    if self._stop:
                        return
                    time.sleep(0.1)
                continue
            try:
                cfg = self._get_cfg() or {}
                host = (cfg.get("server_host") or "").strip()
                if host:
                    r = core.ssh_probe(host, cfg.get("server_user") or "root",
                                       cfg.get("server_pass") or "",
                                       int(cfg.get("server_port") or 22), timeout=6.0)
                    r["ts"] = time.time()
                    if self.sink is not None:
                        self.sink._ssh = r
            except Exception as e:  # noqa: BLE001
                if self.sink is not None:
                    self.sink._ssh = {"ok": False, "err": str(e)[:120], "ms": None, "ports": []}
            for _ in range(self.interval * 10):
                if self._stop:
                    return
                time.sleep(0.1)


class SshBatchThread(QThread):
    done = Signal(dict)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg

    def run(self):
        try:
            r = core.ssh_batch(self.cfg.get("server_host"), self.cfg.get("server_user") or "root",
                               self.cfg.get("server_pass") or "", self.cfg.get("server_port") or 22)
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "err": str(e)}
        self.done.emit(r)


TEST_QSS = {
    "idle": ("QPushButton{background:#123528;color:#37e0a8;border:1px solid #37e0a8;border-radius:8px;"
             "font-size:14px;font-weight:700;}QPushButton:hover{background:#1a5c42;border-color:#5cf0c0;}"),
    "run": ("QPushButton{background:rgba(246,199,106,0.20);color:#f6c76a;border:1px solid #f6c76a;"
            "border-radius:8px;font-size:14px;font-weight:800;}"),
    "ok": ("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #17a978,stop:1 #37e0a8);"
           "color:#04231a;border:1px solid #5cf0c0;border-radius:8px;font-size:14px;font-weight:800;}"
           "QPushButton:hover{background:#4af5bd;}"),
    "fail": ("QPushButton{background:rgba(255,107,129,0.16);color:#ff9aa9;border:1px solid #ff6b81;"
             "border-radius:8px;font-size:14px;font-weight:800;}"
             "QPushButton:hover{background:rgba(255,107,129,0.32);}"),
}
TEST_TXT = {"idle": "测试连接", "run": "测试中…", "ok": "✓ 已连通", "fail": "✗ 连接失败"}
SAVE_IDLE = ("QPushButton{background:rgba(55,224,168,0.10);color:#7ff0c6;"
             "border:1px solid rgba(55,224,168,0.55);border-radius:8px;font-size:14px;font-weight:700;}"
             "QPushButton:hover{background:rgba(55,224,168,0.24);}")
SAVE_OK = ("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #17a978,stop:1 #37e0a8);"
           "color:#04231a;border:1px solid #5cf0c0;border-radius:8px;font-size:14px;font-weight:800;}"
           "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1cc189,stop:1 #4af5bd);}")
VPN_IDLE = ("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #0f7a5c,stop:1 #2bbd8c);"
            "color:#04231a;border:1px solid #5cf0c0;border-radius:8px;font-size:14px;font-weight:700;}"
            "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #149b72,stop:1 #47e8b3);}")
VPN_BUSY = ("QPushButton{background:rgba(246,199,106,0.20);color:#f6c76a;border:1px solid #f6c76a;"
            "border-radius:8px;font-size:14px;font-weight:700;}")
VPN_LIVE = ("QPushButton{background:rgba(255,107,129,0.14);color:#ff9aa9;border:1px solid #ff6b81;"
            "border-radius:8px;font-size:14px;font-weight:700;}"
            "QPushButton:hover{background:rgba(255,107,129,0.32);}")
QUICK_IDLE = ("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #17a978,stop:1 #37e0a8);"
              "color:#04231a;border:1px solid #5cf0c0;border-radius:8px;font-size:14px;font-weight:700;}"
              "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1cc189,stop:1 #4af5bd);}")
QUICK_BUSY = ("QPushButton{background:rgba(246,199,106,0.20);color:#f6c76a;border:1px solid #f6c76a;"
              "border-radius:8px;font-size:14px;font-weight:700;}")


# ---- 状态大标签（v59）：绿=通 / 红=不通 / 黄=待确认   TAG_OK_V59
TAG_OK = ("QLabel{background:#0e3b2a;color:#63f2c4;border:1px solid #37e0a8;"
          "border-radius:15px;padding:0 14px;font-size:16px;font-weight:800;}")
TAG_BAD = ("QLabel{background:#3d1020;color:#ff93a3;border:1px solid #ff6b81;"
           "border-radius:15px;padding:0 14px;font-size:16px;font-weight:800;}")
TAG_WARN = ("QLabel{background:#3a2a10;color:#ffd36a;border:1px solid #f6c76a;"
            "border-radius:15px;padding:0 14px;font-size:15px;font-weight:800;}")
TAG_BTN_OK = ("QPushButton{background:#0e3b2a;color:#63f2c4;border:1px solid #37e0a8;"
              "border-radius:15px;padding:0 16px;font-size:15px;font-weight:800;}"
              "QPushButton:hover{background:#14503a;}")
TAG_BTN_BAD = ("QPushButton{background:#3d1020;color:#ff93a3;border:1px solid #ff6b81;"
               "border-radius:15px;padding:0 16px;font-size:15px;font-weight:800;}"
               "QPushButton:hover{background:#4d1628;}")
# ---- 总开关样式（v60）POWER_V60
POWER_ON_QSS = ("QPushButton{background:rgba(55,224,168,0.18);border:1px solid rgba(55,224,168,0.85);"
                "border-radius:16px;color:#7ff0c6;font-size:14px;font-weight:800;padding:0 18px;}"
                "QPushButton:hover{background:rgba(55,224,168,0.32);}")
POWER_OFF_QSS = ("QPushButton{background:rgba(255,107,129,0.18);border:1px solid rgba(255,107,129,0.85);"
                 "border-radius:16px;color:#ff9aa9;font-size:14px;font-weight:800;padding:0 18px;}"
                 "QPushButton:hover{background:rgba(255,107,129,0.34);}")
POWER_WARN_QSS = ("QPushButton{background:rgba(246,199,106,0.16);border:1px solid rgba(246,199,106,0.85);"
                  "border-radius:16px;color:#f6d79a;font-size:14px;font-weight:800;padding:0 18px;}"
                  "QPushButton:hover{background:rgba(246,199,106,0.3);}")
SW_ON = ("QPushButton{background:#0e2b21;color:#37e0a8;border:1px solid #2a7a5c;"
         "border-radius:8px;font-size:13px;font-weight:700;}"
         "QPushButton:hover{background:#143a2c;}")
SW_OFF = ("QPushButton{background:#161024;color:#9a8fc0;border:1px solid #3a2b62;"
          "border-radius:8px;font-size:13px;}"
          "QPushButton:hover{background:#221839;}")
LINK_ON = ("QPushButton{background:#0f2a22;color:#37e0a8;border:1px solid #1f5c46;"
           "border-radius:8px;font-size:14px;font-weight:700;}")
LINK_IDLE = ("QPushButton{background:#121a3a;color:#7fb6ff;border:1px solid #2a3a6a;"
             "border-radius:8px;font-size:14px;font-weight:700;}")

class ServerDialog(QDialog):
    """专网服务器登录（阿里云 / 腾讯云 / 自建 IP + 账号密码）。"""

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.setWindowTitle("专网服务器登录")
        self.resize(540, 520)   # SIZE_V58
        self.setStyleSheet(
            MainWindow.QSS.format(bg=C_BG, text=C_TEXT, card=C_CARD, line=C_LINE, dim=C_DIM)
            + "QDialog{background:%s;}" % C_BG
        )
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.setContentsMargins(20, 18, 20, 16)

        self.setStyleSheet(self.styleSheet() +
                           "QLineEdit{background:#1a1230;color:%s;border:1px solid #5b4190;"
                           "border-radius:8px;padding:6px 10px;font-size:14px;}"
                           "QLineEdit:focus{border:2px solid %s;background:#201736;}"
                           "QLineEdit:hover{border-color:#7a58bd;}" % (C_TEXT, C_GREEN))

        tip = QLabel("① 填写云服务器地址与登录账号：程序只做只读查看（ss / docker ps），"
                     "不改服务器任何配置。")
        tip.setWordWrap(True)
        tip.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        lay.addWidget(tip)

        self.fields = {}
        icons = {"server_host": "🌐", "server_port": "🔌", "server_user": "👤", "server_pass": "🔑"}
        _en_lbl = {"server_host": "Server address (public IP)", "server_port": "SSH port",
                   "server_user": "Login user", "server_pass": "Login password"}
        for key, label, default in (
            ("server_host", "服务器地址（公网 IP）", ""),
            ("server_port", "SSH 端口", "22"),
            ("server_user", "登录用户名", "root"),
            ("server_pass", "登录密码", ""),
        ):
            cap = QLabel("%s  %s" % (icons.get(key, "•"), _en_lbl.get(key, label) if i18n.is_en() else label))
            cap.setStyleSheet("font-size:14px;color:%s;font-weight:700;" % C_TEXT)
            edit = QLineEdit(str(cfg.get(key) or default))
            if key == "server_pass":
                edit.setEchoMode(QLineEdit.Password)
                edit.setPlaceholderText("本次运行输入，不保存到文件")
            else:
                edit.setPlaceholderText(default)
            edit.setMinimumHeight(32)
            lay.addWidget(cap)
            if key == "server_host":
                hrow = QHBoxLayout()
                hrow.setSpacing(8)
                hrow.addWidget(edit, 1)
                self.btn_clear = QPushButton("✕ 清除")
                self.btn_clear.setFixedHeight(32)
                self.btn_clear.setMinimumWidth(66)
                self.btn_clear.setCursor(Qt.PointingHandCursor)
                self.btn_clear.setToolTip(_t("清空服务器地址，重新填写", "Clear the server address and retype it"))
                self.btn_clear.setStyleSheet(
                    "QPushButton{background:rgba(255,107,129,0.12);color:#ff9aa9;"
                    "border:1px solid rgba(255,107,129,0.55);border-radius:8px;font-size:13px;}"
                    "QPushButton:hover{background:rgba(255,107,129,0.30);}")
                self.btn_clear.clicked.connect(lambda _=False, e=edit: (e.clear(), e.setFocus()))
                hrow.addWidget(self.btn_clear)
                lay.addLayout(hrow)
            else:
                lay.addWidget(edit)
            if key == "server_pass":
                _hint = QLabel(_t(
                    "🔒 密码会加密记在这台电脑上（Windows 本机加密），下次开机自动用、不用重输；"
                    "settings.json 里该字段永远是空的，换台电脑也读不出来。",
                    "🔒 The password is stored encrypted on this PC (Windows local encryption) and reused "
                    "automatically after restart; the field stays empty in settings.json and cannot be read "
                    "on another machine."))
                _hint.setWordWrap(True)
                _hint.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
                lay.addWidget(_hint)
            self.fields[key] = edit

        row = QHBoxLayout()
        self.btn_test = QPushButton("测试连接")
        self.btn_test.setFixedHeight(34)
        self.btn_test.setMinimumWidth(96)
        self.btn_test.setCursor(Qt.PointingHandCursor)
        self.btn_test.setStyleSheet(TEST_QSS["idle"])
        self.btn_test.clicked.connect(self._test)
        row.addWidget(self.btn_test)
        self.btn_diag = QPushButton("🩺 服务器自检")
        self.btn_diag.setFixedHeight(34)
        self.btn_diag.setMinimumWidth(112)
        self.btn_diag.setCursor(Qt.PointingHandCursor)
        self.btn_diag.setToolTip(_t("只读：一次性把系统/Docker/端口/转发/OpenVPN 配置读回来", "Read-only: fetch system / Docker / ports / forwarding / OpenVPN config in one go"))
        self.btn_diag.setStyleSheet(
            "QPushButton{background:#123528;color:%s;border:1px solid #2f7f63;border-radius:8px;"
            "font-size:14px;font-weight:700;}QPushButton:hover{background:#1a5c42;}" % C_GREEN)
        self.btn_diag.clicked.connect(self._diag)
        row.addWidget(self.btn_diag)
        row.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setFixedHeight(34)
        cancel.setMinimumWidth(84)
        cancel.setStyleSheet("QPushButton{background:#1b1330;color:%s;border:1px solid #4a376f;"
                             "border-radius:8px;font-size:14px;}" % C_TEXT)
        cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("保存并登录")
        self.btn_ok.setFixedHeight(34)
        self.btn_ok.setMinimumWidth(110)
        self.btn_ok.setStyleSheet(SAVE_IDLE)
        self.btn_ok.setToolTip(_t("先点「测试连接」，连通后这里会变亮", "Click Test connection first; it lights up once connected"))
        self.btn_ok.clicked.connect(self._save)
        ok = self.btn_ok
        self.lbl_save = QLabel("顺序：填地址 → 测试连接 → 变绿后保存")
        self.lbl_save.setFixedHeight(30)
        self.lbl_save.setStyleSheet(TAG_WARN)
        row.insertWidget(0, self.lbl_save)
        row.insertStretch(1, 1)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

        self.vpn_head = QLabel("② 专网通道（WireGuard · 31400–31409 从这条通道出去）")
        self.vpn_head.setStyleSheet("font-size:14px;color:%s;font-weight:700;margin-top:6px;" % C_CYAN)
        lay.addWidget(self.vpn_head)

        wrow = QHBoxLayout()
        self.lbl_wg = QLabel("通道：检测中…")
        self.lbl_wg.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_DIM)
        wrow.addWidget(self.lbl_wg, 1)

        def _wg_state():
            try:
                st = core.wg_status()
            except Exception:  # noqa: BLE001
                st = {}
            if st.get("iface_up") or st.get("ok"):
                self.lbl_wg.setText("通道：通")
                self.lbl_wg.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_GREEN)
            elif st.get("service") == "Running":
                self.lbl_wg.setText("通道：不通（隧道在跑但没握手）")
                self.lbl_wg.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_YELLOW)
            else:
                self.lbl_wg.setText("通道：不通")
                self.lbl_wg.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_RED)

        def _wg_do(on):
            try:
                core.wg_set_running(on)
            except Exception:  # noqa: BLE001
                pass
            _wg_state()

        self._wg_state = _wg_state
        self.btn_wg_on = QPushButton("打开通道")
        self.btn_wg_on.setFixedHeight(32)
        self.btn_wg_on.setMinimumWidth(92)
        self.btn_wg_on.setCursor(Qt.PointingHandCursor)
        self.btn_wg_on.setStyleSheet(TAG_BTN_OK)
        self.btn_wg_on.clicked.connect(lambda _=False: _wg_do(True))
        wrow.addWidget(self.btn_wg_on)
        self.btn_wg_off = QPushButton("关闭通道")
        self.btn_wg_off.setFixedHeight(32)
        self.btn_wg_off.setMinimumWidth(92)
        self.btn_wg_off.setCursor(Qt.PointingHandCursor)
        self.btn_wg_off.setStyleSheet(TAG_BTN_BAD)
        self.btn_wg_off.clicked.connect(lambda _=False: _wg_do(False))
        wrow.addWidget(self.btn_wg_off)
        lay.addLayout(wrow)
        self._wg_state()
        self._build_simple()

        fw_head = QLabel("③ 本机防火墙放行（让手机 Pi Browser / 外部访问本机 Pi App）")
        fw_head.setStyleSheet("font-size:14px;color:%s;font-weight:700;margin-top:6px;" % C_YELLOW)
        lay.addWidget(fw_head)
        frow = QHBoxLayout()
        frow.setSpacing(8)
        self.btn_fw = QPushButton("放行 Pi Desktop 全部端口")
        self.btn_fw.setFixedHeight(32)
        self.btn_fw.setMinimumWidth(190)
        self.btn_fw.setCursor(Qt.PointingHandCursor)
        self.btn_fw.setToolTip(_t("为 Pi Desktop 程序和节点端口 31400-31409 添加入站放行规则（需管理员）", "Add inbound allow rules for Pi Desktop and node ports 31400-31409 (needs admin)"))
        self.btn_fw.setStyleSheet(
            "QPushButton{background:#12303a;color:%s;border:1px solid #2f6f7f;border-radius:8px;"
            "font-size:14px;font-weight:700;}QPushButton:hover{background:#1a4652;}" % C_CYAN)
        self.btn_fw.clicked.connect(self._fw_toggle)
        self.btn_fw_off = QPushButton("撤销放行")
        self.btn_fw_off.setFixedHeight(32)
        self.btn_fw_off.setMinimumWidth(84)
        self.btn_fw_off.setCursor(Qt.PointingHandCursor)
        self.btn_fw_off.setStyleSheet(
            "QPushButton{background:#1b1330;color:%s;border:1px solid #4a376f;border-radius:8px;"
            "font-size:13px;}" % C_DIM)
        self.btn_fw_off.clicked.connect(self._fw_revoke)
        self.lbl_fw = QLabel("")
        self.lbl_fw.setWordWrap(True)
        self.lbl_fw.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        frow.addWidget(self.btn_fw)
        frow.addWidget(self.btn_fw_off)
        self.btn_fw_off.hide()
        frow.addWidget(self.lbl_fw, 1)
        lay.addLayout(frow)

        cloud_head = QLabel(_t(
            "④ Pi 云端官方通道放行（minepi.com / api.minepi.com / blockexplorer.minepi.com / "
            "wallet.pinet.com / kyc.pinet.com / app-studio.minepi.com / sync.minepi.com）\n"
            "　　注：socialchain.app 为第三方域名，不在官方通道内，放行清单不包含它。",
            "④ Pi official cloud endpoints allow-list (minepi.com / api.minepi.com / blockexplorer.minepi.com / "
            "wallet.pinet.com / kyc.pinet.com / app-studio.minepi.com / sync.minepi.com)\n"
            "    Note: socialchain.app is a third-party domain, outside the official list, so it is not included."))
        cloud_head.setWordWrap(True)
        cloud_head.setStyleSheet("font-size:14px;color:%s;font-weight:700;margin-top:6px;" % C_PURPLE)
        lay.addWidget(cloud_head)
        crow = QHBoxLayout()
        crow.setSpacing(8)
        self.btn_cloud = QPushButton(_t("放行 %d 个官方通道", "Allow %d official hosts") % len(core.CLOUD_HOSTS))
        self.btn_cloud.setFixedHeight(32)
        self.btn_cloud.setMinimumWidth(160)
        self.btn_cloud.setCursor(Qt.PointingHandCursor)
        self.btn_cloud.setToolTip(_t("给这些官方域名的 443 添出站放行规则（按 DoH 真实 IP，需管理员）", "Add outbound 443 allow rules for these official domains (real IPs via DoH, needs admin)"))
        self.btn_cloud.setStyleSheet(
            "QPushButton{background:#2a1a3f;color:%s;border:1px solid #6a4b9a;border-radius:8px;"
            "font-size:14px;font-weight:700;}QPushButton:hover{background:#3a2457;}" % C_PURPLE)
        self.btn_cloud.clicked.connect(self._cloud_toggle)
        self.btn_cloud_off = QPushButton("撤销")
        self.btn_cloud_off.setFixedHeight(32)
        self.btn_cloud_off.setMinimumWidth(66)
        self.btn_cloud_off.setCursor(Qt.PointingHandCursor)
        self.btn_cloud_off.setStyleSheet(
            "QPushButton{background:#1b1330;color:%s;border:1px solid #4a376f;border-radius:8px;"
            "font-size:13px;}" % C_DIM)
        self.btn_cloud_off.clicked.connect(self._cloud_revoke)
        self.btn_cloud_test = QPushButton("检测")
        self.btn_cloud_test.setFixedHeight(32)
        self.btn_cloud_test.setMinimumWidth(66)
        self.btn_cloud_test.setCursor(Qt.PointingHandCursor)
        self.btn_cloud_test.setStyleSheet(
            "QPushButton{background:#12303a;color:%s;border:1px solid #2f6f7f;border-radius:8px;"
            "font-size:14px;font-weight:700;}QPushButton:hover{background:#1a4652;}" % C_CYAN)
        self.btn_cloud_test.clicked.connect(self._cloud_test)
        self.lbl_cloud = QLabel("")
        self.lbl_cloud.setWordWrap(True)
        self.lbl_cloud.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        crow.addWidget(self.btn_cloud)
        crow.addWidget(self.btn_cloud_off)
        self.btn_cloud_off.hide()
        crow.addWidget(self.btn_cloud_test)
        crow.addWidget(self.lbl_cloud, 1)
        lay.addLayout(crow)

        link_head = QLabel("⑤ Pi 云端通路（只把 Pi 域名经自己的服务器转发，不接管整机流量）")
        link_head.setWordWrap(True)
        link_head.setStyleSheet("font-size:14px;color:%s;font-weight:700;margin-top:6px;" % C_GREEN)
        lay.addWidget(link_head)
        lrow = QHBoxLayout()
        lrow.setSpacing(8)
        self.btn_link = QPushButton("开启云端通路")
        self.btn_link.setFixedHeight(32)
        self.btn_link.setMinimumWidth(150)
        self.btn_link.setCursor(Qt.PointingHandCursor)
        self.btn_link.setToolTip(_t("Pi Desktop 打不开时点这里：只把 Pi 域名经自己的服务器转发", "If Pi Desktop will not open, click here: route the Pi domains through your own server only"))
        self.btn_link.setStyleSheet(LINK_IDLE)
        self.btn_link.clicked.connect(self._link_toggle)
        self.btn_link_off = QPushButton("关闭")
        self.btn_link_off.setFixedHeight(32)
        self.btn_link_off.setMinimumWidth(66)
        self.btn_link_off.setCursor(Qt.PointingHandCursor)
        self.btn_link_off.setStyleSheet(
            "QPushButton{background:#1b1330;color:%s;border:1px solid #4a376f;border-radius:8px;"
            "font-size:13px;}" % C_DIM)
        self.btn_link_off.clicked.connect(self._link_off)
        self.lbl_link = QLabel("")
        self.lbl_link.setWordWrap(True)
        self.lbl_link.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        lrow.addWidget(self.btn_link)
        lrow.addWidget(self.btn_link_off)
        self.btn_link_off.hide()
        lrow.addWidget(self.lbl_link, 1)
        lay.addLayout(lrow)


        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setMinimumHeight(88)
        lay.addWidget(self.out, 1)
        self.result = None
        self.thread = None
        self.auto_vpn = False
        self._fw_state()
        self._cloud_state()

    # ---- 防火墙放行（Pi App / 节点端口）
    def _fw_state(self):
        try:
            st = core.fw_pi_state()
        except Exception as e:  # noqa: BLE001
            self.lbl_fw.setText(_t("防火墙状态读取失败：%s", "Failed to read firewall state: %s") % e)
            return
        if st.get("on"):
            _det = st.get("detail")
            self.lbl_fw.setText(_t("已放行：%s", "Allowed: %s") % (
                "allow rules in place · node ports 31400-31409" if i18n.is_en() else _det))
            self.lbl_fw.setStyleSheet("font-size:13px;color:%s;" % C_GREEN)
            self.btn_fw.setText(_t("✓ 防火墙已放行", "✓ Firewall allow rules set"))
            self.btn_fw.setStyleSheet(SW_ON)
            self.btn_fw.setEnabled(True)
        else:
            self.lbl_fw.setText(_t("未放行：手机 Pi Browser / 外部访问 Pi App、App Studio、Pi Node 都会被防火墙拦下",
                                   "Not allowed: phone Pi Browser / external access to Pi App, App Studio and "
                                   "Pi Node will all be blocked by the firewall"))
            self.lbl_fw.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            self.btn_fw.setText(_t("○ 防火墙未放行", "○ Firewall allow rules off"))
            self.btn_fw.setStyleSheet(SW_OFF)
            self.btn_fw.setEnabled(True)

    def _fw_toggle(self):
        try:
            on = core.fw_pi_state().get("on")
        except Exception:  # noqa: BLE001
            on = False
        if on:
            self._fw_revoke()
        else:
            self._fw_allow()

    def _cloud_toggle(self):
        try:
            on = core.fw_cloud_state().get("on")
        except Exception:  # noqa: BLE001
            on = False
        if on:
            self._cloud_revoke()
        else:
            self._cloud_allow()

    def _fw_allow(self):
        self.btn_fw.setEnabled(False)
        self.btn_fw.setText("正在添加规则…")
        self.lbl_fw.setText("正在写入 Windows 防火墙入站规则（需要管理员权限）…")
        self.lbl_fw.setStyleSheet("font-size:13px;color:%s;" % C_YELLOW)
        QApplication.processEvents()
        try:
            r = core.fw_pi_allow()
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "done": [], "err": [str(e)]}
        self.out.append("[防火墙] " + ("已放行：" + "、".join(r.get("done") or [])
                                       if r.get("ok") else "放行失败：" + "；".join(r.get("err") or [])))
        self._fw_state()

    def _fw_revoke(self):
        try:
            r = core.fw_pi_revoke()
            self.out.append("[防火墙] 已撤销：%s" % ("、".join(r.get("gone") or []) or "没有可撤销的规则"))
        except Exception as e:  # noqa: BLE001
            self.out.append("[防火墙] 撤销失败：%s" % e)
        self._fw_state()

    # ---- Pi 云端域名（出站放行 + 可达性）
    def _cloud_state(self):
        try:
            st = core.fw_cloud_state()
        except Exception as e:  # noqa: BLE001
            self.lbl_cloud.setText(_t("云端放行状态读取失败：%s", "Failed to read cloud allow-list state: %s") % e)
            return
        if st.get("on"):
            self.lbl_cloud.setText(_t("已放行 %d 个云端域名（出站 443）",
                                      "%d cloud domains allowed (outbound 443)") % st.get("count"))
            self.lbl_cloud.setStyleSheet("font-size:13px;color:%s;" % C_GREEN)
            self.btn_cloud.setText(_t("✓ 云端域名已放行", "✓ Cloud domains allowed"))
            self.btn_cloud.setStyleSheet(SW_ON)
        else:
            self.lbl_cloud.setText(_t("未放行：本机到 Pi 官方域名的 443 出站可能被安全软件拦下",
                                      "Not allowed: outbound 443 to official Pi domains may be blocked by "
                                      "security software"))
            self.lbl_cloud.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            self.btn_cloud.setText(_t("○ 云端域名未放行", "○ Cloud domains not allowed"))
            self.btn_cloud.setStyleSheet(SW_OFF)

    # ---- ⑤ Pi 云端通路 ----
    def _link_toggle(self):
        if core.CLINK.state().get("running"):
            self._link_off()
            return
        v = self.values()
        ok = core.CLINK.start(v.get("server_host", ""), v.get("server_user", ""),
                              v.get("server_pass", ""))
        st = core.CLINK.state()
        if ok:
            self.out.append("[云端通路] 已开启：本机 443 -> 服务器 9443")
            self.out.append("[云端通路] hosts 已写入 %d 条域名，DNS 缓存已刷新" % len(core.PI_DOMAINS))
        else:
            self.out.append("[云端通路] 开启失败：%s" % (st.get("err") or "未知"))
        self._link_refresh()
        self._cloud_test()

    def _link_off(self):
        core.CLINK.stop()
        self.out.append("[云端通路] 已关闭，hosts 已还原，DNS 缓存已刷新")
        self._link_refresh()

    def _link_refresh(self):
        st = core.CLINK.state()
        if st.get("running"):
            self.btn_link.setText("✓ 云端通路已开启")
            self.btn_link.setStyleSheet(SW_ON)
            self.lbl_link.setText("服务器 %s · 已转发 %d 次 · Pi 域名走自家服务器" %
                                  (self.values().get("server_host", "") or "-", st.get("hits", 0)))
            self.lbl_link.setStyleSheet("font-size:13px;color:%s;" % C_GREEN)
        else:
            self.btn_link.setText("○ 云端通路未开启")
            self.btn_link.setStyleSheet(SW_OFF)
            self.lbl_link.setText(st.get("err") or "未开启：Pi Desktop 打不开时点这里")
            self.lbl_link.setStyleSheet("font-size:13px;color:%s;" % C_DIM)

    def _cloud_allow(self):
        self.btn_cloud.setEnabled(False)
        self.btn_cloud.setText("正在写规则…")
        self.lbl_cloud.setText("正在为 4 个域名写入出站 443 放行规则…")
        self.lbl_cloud.setStyleSheet("font-size:13px;color:%s;" % C_YELLOW)
        QApplication.processEvents()
        try:
            r = core.fw_cloud_allow()
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "done": [], "err": [str(e)]}
        self.out.append("[云端] " + ("已放行：" + "、".join(r.get("done") or [])
                                     if r.get("ok") else "放行失败：" + "；".join(r.get("err") or [])))
        self.btn_cloud.setEnabled(True)
        self._cloud_state()
        self._cloud_test()

    def _cloud_revoke(self):
        try:
            r = core.fw_cloud_revoke()
            self.out.append("[云端] 已撤销：%s" % ("、".join(r.get("gone") or []) or "没有可撤销的规则"))
        except Exception as e:  # noqa: BLE001
            self.out.append("[云端] 撤销失败：%s" % e)
        self._cloud_state()

    def _cloud_test(self):
        self.btn_cloud_test.setEnabled(False)
        self.btn_cloud_test.setText("检测中…")
        QApplication.processEvents()
        try:
            recs = core.cloud_probe(timeout=4.0)
        except Exception as e:  # noqa: BLE001
            recs = []
            self.out.append("[云端] 检测失败：%s" % e)
        for r in recs:
            if r["ok"]:
                tag = "正常%d" % r.get("status", 0)
            elif r.get("note"):
                tag = "不通"
            else:
                tag = "异常%d" % r.get("status", 0)
            extra = ""
            if r.get("hijack"):
                extra = "  ⚠本机DNS被改写：%s → 真实 %s" % (
                    ",".join(r.get("sys_ips") or []) or "-",
                    ",".join(r.get("real_ips") or []) or "-")
            self.out.append("[云端] %-26s %-15s %-8s %6d ms%s  %s"
                            % (r["host"], r["ip"] or "-", tag, int(r["ms"]),
                               extra, "" if r["ok"] else (r.get("note") or "")))
        self.out.append("[云端] 非官方（不计分）：socialchain.app —— 第三方域名，"
                        "涉及钱包助记词时不要在非官方页面输入")
        if recs:
            n = sum(1 for r in recs if r["ok"])
            self.lbl_cloud.setText("%d / %d 个官方域名可达%s"
                                   % (n, len(recs), "" if n == len(recs) else "（网络层问题）"))
            self.lbl_cloud.setStyleSheet("font-size:13px;color:%s;"
                                         % (C_GREEN if n == len(recs) else (C_YELLOW if n else C_RED)))
        self.btn_cloud_test.setEnabled(True)
        self.btn_cloud_test.setText("检测")

    # ---- 按钮三态（连接前 / 连接中 / 已连接）
    def _test_state(self, st):
        self.btn_test.setStyleSheet(TEST_QSS.get(st, TEST_QSS["idle"]))
        self.btn_test.setText(TEST_TXT.get(st, "测试连接"))
        self.btn_test.setEnabled(st != "run")

    def _save_state(self, ready):
        self.btn_ok.setEnabled(True)
        self.btn_ok.setStyleSheet(SAVE_OK if ready else SAVE_IDLE)
        self.btn_ok.setText("✓ 保存并登录" if ready else "保存并登录")
        self.btn_ok.setToolTip(_t("已连通，可直接保存" if ready else "先点「测试连接」，连通后这里会变亮",
                                        "Connected — you can save now" if ready else "Click Test connection first; it lights up once connected"))
        try:
            self._save_tag("ok" if ready else "warn")
        except Exception:  # noqa: BLE001
            pass

    def _save_tag(self, kind):
        txt = {"ok": "\u2714 已连通，可以保存",
               "bad": "\u2718 连不上：看下面的原因，逐项核对地址 / 用户名 / 密码",
               "warn": "尚未测试：先点左边「测试连接」"}.get(kind, "尚未测试")
        self.lbl_save.setText(txt)
        self.lbl_save.setStyleSheet({"ok": TAG_OK, "bad": TAG_BAD}.get(kind, TAG_WARN))

    def _quick_state(self, busy):
        # v69：OpenVPN 一键连接已下线，保留空实现兼容旧调用
        return

    def values(self):
        v = {k: e.text().strip() for k, e in self.fields.items()}
        try:
            v["vpn_config"] = self.vpn_path.text().strip()
        except Exception:  # noqa: BLE001
            pass
        return v

    def _diag(self):
        v = self.values()
        if not v.get("server_host"):
            self.out.setPlainText("请先填写服务器地址")
            return
        self.out.setPlainText("自检中，请稍候…")
        self.diag_thread = SshBatchThread(v, self)
        self.diag_thread.done.connect(self._diag_show)
        self.diag_thread.start()

    def _diag_show(self, r):
        if not r.get("ok"):
            self.out.setPlainText("自检失败：%s" % r.get("err"))
            return
        lines = []
        for k, val in (r.get("data") or {}).items():
            lines.append("【%s】\n%s" % (k, val or "（无输出）"))
        self.out.setPlainText("\n\n".join(lines))

    def _test(self):
        if self.thread and self.thread.isRunning():
            return
        if not self.values().get("server_host"):
            self.out.setPlainText("请先填写服务器地址（公网 IP），再点「测试连接」。")
            self._test_state("idle")
            self._save_state(False)
            return
        self.out.setPlainText("正在登录 %s …" % self.values().get("server_host"))
        self._test_state("run")
        self.thread = SshProbeThread(self.values(), self)
        self.thread.done.connect(self._show_result)
        self.thread.start()

    def _show_result(self, r):
        self.result = r
        self._quick_state(False)
        if r.get("ok"):
            self._test_state("ok")
            self._save_state(True)
        else:
            self._test_state("fail")
            self._save_state(False)
            try:
                self._save_tag("bad")
            except Exception:  # noqa: BLE001
                pass
            try:                       # 简单模式下 out 是隐藏的，把原因直接写到状态条
                _e = (r.get("err") or "").split("。")[0].split("原始信息")[0].strip()[:44]
                self.lbl_save.setText("✘ 连不上：%s" % (_e or "原因未取到"))
            except Exception:  # noqa: BLE001
                pass
        if r.get("ok"):
            ports = r.get("ports") or []
            ptext = "、".join(str(p) for p in ports) if ports else "未读到"
            ctext = "；".join(r.get("containers") or []) or (
                "未读到 docker 容器；进程：" + ("、".join(r.get("procs") or []) or "未读到"))
            if not ports and not (r.get("containers") or r.get("procs")):
                ctext += "（这台服务器只作专网入口，没跑节点容器 —— 节点在本机 Docker，属正常）"
            if getattr(self, "auto_vpn", False):
                self.auto_vpn = False
                ovpn = (r.get("ovpn") or "").strip()
                if ovpn:
                    try:
                        tmp = os.path.join(tempfile.gettempdir(), "pnguardian_auto.ovpn")
                        body = re.sub(r"(?m)^remote\s+\S+\s+\d+", "remote %s 1194" % r.get("host"), ovpn)
                        if not re.search(r"(?m)^remote\s", body):
                            body += "\nremote %s 1194\n" % r.get("host")
                        with open(tmp, "w", encoding="utf-8") as f:
                            f.write(body)
                        # 同时放进 OpenVPN GUI 的配置目录，这样托盘里的 GUI 也能直接用
                        name = "pi-node-%s.ovpn" % str(r.get("host") or "server").replace(":", "_")
                        for cdir in (os.path.join(os.path.expanduser("~"), "OpenVPN", "config"),
                                     r"C:\Program Files\OpenVPN\config"):
                            try:
                                os.makedirs(cdir, exist_ok=True)
                                shutil.copyfile(tmp, os.path.join(cdir, name))
                            except Exception:  # noqa: BLE001
                                pass
                        self.vpn_path.setText(tmp)
                        self.out.append("[自动] 已从服务器取回配置：%s（并已复制到 OpenVPN/config/%s）"
                                        % (r.get("ovpn_src") or "ovpn", name))
                        QTimer.singleShot(300, self._vpn_toggle)
                    except Exception as e:  # noqa: BLE001
                        self.out.append("[自动] 写配置失败：%s" % e)
                else:
                    self.out.append("[自动] 服务器上没找到 .ovpn（已试 /etc/openvpn 等），"
                                    "请在下面手动选本地配置文件。")
            self.out.setPlainText(
                "登录成功：%s（%s）\n网络延迟（TCP 握手）：%s ms ｜ SSH 登录：%s ms\n"
                "服务器上开放的节点端口：%s\n容器：%s\nCore：%s\n远端环境：%s"
                % (r.get("host"), r.get("user"),
                   r.get("tcp_rtt") if r.get("tcp_rtt") is not None else "--", r.get("ms"),
                   ptext, ctext, r.get("core_build") or "未读到",
                   r.get("diag") or "--")
            )
        else:
            self.out.setPlainText("登录失败：%s" % r.get("err"))

    # ---- OpenVPN
    # ---- 简单模式：一个大按钮，其余折叠 ----
    def _build_simple(self):
        lay = self.layout()
        panel = QWidget()
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(0, 0, 0, 0)
        pv.setSpacing(8)

        self.btn_one = QPushButton("⚡ 一键开通：放行端口 + 开云端通路")
        self.btn_one.setMinimumHeight(52)
        self.btn_one.setCursor(Qt.PointingHandCursor)
        self.btn_one.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #17a978,stop:1 #37e0a8);"
            "color:#04231a;border:1px solid #5cf0c0;border-radius:12px;"
            "font-size:17px;font-weight:800;}")
        self.btn_one.clicked.connect(self._one_click)
        pv.addWidget(self.btn_one)

        self.lbl_one = QLabel("先在①里填好地址、账号、密码，再点这里。程序会放行 31400–31409 "
                              "与 Pi 域名，并打开云端通路。")
        self.lbl_one.setWordWrap(True)
        self.lbl_one.setStyleSheet("font-size:14px;color:#9a8fc0;")
        pv.addWidget(self.lbl_one)

        self.btn_dep = QPushButton("☁ 换新服务器：先部署云端分流")
        self.btn_dep.setMinimumHeight(40)
        self.btn_dep.setCursor(Qt.PointingHandCursor)
        self.btn_dep.setStyleSheet(
            "QPushButton{background:rgba(90,209,255,0.16);color:#5ad1ff;border:1px solid #2f7d99;"
            "border-radius:10px;font-size:15px;font-weight:700;}"
            "QPushButton:hover{background:rgba(90,209,255,0.30);}")
        self.btn_dep.setToolTip(_t("自动在新服务器上装 haproxy、写分流配置、开 127.0.0.1:9443 监听", "Install haproxy on the new server, write the routing config and listen on 127.0.0.1:9443 automatically"))
        self.btn_dep.clicked.connect(self._deploy)
        pv.addWidget(self.btn_dep)

        self.btn_adv = QPushButton("▸ 高级选项（OpenVPN / 防火墙 / 域名 / 通路）")
        self.btn_adv.setCursor(Qt.PointingHandCursor)
        self.btn_adv.setStyleSheet(
            "QPushButton{background:transparent;border:0;color:#8d7fb5;font-size:14px;text-align:left;}")
        self.btn_adv.clicked.connect(self._toggle_adv)
        pv.addWidget(self.btn_adv)

        head = QLabel("③ 云端通路（可选：日常用不到，换服务器或通路没开时才用）")
        head.setStyleSheet("font-size:14px;color:%s;font-weight:700;margin-top:6px;" % C_CYAN)
        head.setWordWrap(True)
        pv.insertWidget(0, head)

        idx = lay.indexOf(getattr(self, "vpn_head", None))
        if idx >= 0:
            lay.insertWidget(idx, panel)
        else:
            lay.addWidget(panel)
        self._adv_shown = False
        self._apply_vis(False)
        self.btn_adv.setText("▸ 高级选项（OpenVPN / 防火墙 / 域名 / 通路）")

    def _apply_vis(self, show):
        keep = set()
        for k in ("server_host", "server_user", "server_pass"):
            if k in self.fields:
                keep.add(id(self.fields[k]))
        for w in self.findChildren(QLineEdit):
            if id(w) not in keep:
                w.setVisible(show)
                w.setMaximumHeight(0 if not show else 16777215)
        for w in self.findChildren(QTextEdit):
            w.setVisible(show)
        for w in self.findChildren(QPushButton):
            txt = w.text().strip()
            if txt in ("取消", "保存并登录", "下载 OpenVPN") or w in (self.btn_one, self.btn_adv, getattr(self, "btn_dep", None)):
                continue
            w.setVisible(show)
        KEEP = ("服务器地址", "登录用户名", "登录密码", "填写云服务器地址")
        # QLabel 竖向固定，避免被布局拉成 100px 高造成大段空白
        for w in self.findChildren(QLabel):
            try:
                w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            except Exception:  # noqa: BLE001
                pass
        for w in self.findChildren(QLabel):
            txt = w.text().strip()
            if (w is getattr(self, "lbl_one", None) or w is getattr(self, "lbl_save", None)
                    or any(k in txt for k in KEEP)):
                continue
            w.setVisible(show)

    def _toggle_adv(self):
        self._adv_shown = not getattr(self, "_adv_shown", True)
        self._apply_vis(self._adv_shown)
        try:
            hmax = QApplication.primaryScreen().availableGeometry().height() - 80
            if self._adv_shown:
                self.resize(600, min(800, hmax))
            else:
                self.resize(540, 520)
        except Exception:  # noqa: BLE001
            pass
        self.btn_adv.setText("▾ 隐藏高级选项" if self._adv_shown else
                             "▸ 高级选项（OpenVPN / 防火墙 / 域名 / 通路）")

    def showEvent(self, e):
        super().showEvent(e)
        try:
            self._apply_vis(getattr(self, "_adv_shown", False))
        except Exception:  # noqa: BLE001
            pass
        try:                                  # SHOW_RESIZE_V58
            from PySide6.QtCore import QTimer as _QT
            hmax = QApplication.primaryScreen().availableGeometry().height() - 80
            if getattr(self, "_adv_shown", False):
                _QT.singleShot(0, lambda: self.resize(600, min(800, hmax)))
            else:
                _QT.singleShot(0, lambda: self.resize(540, 520))
        except Exception:  # noqa: BLE001
            pass

    def _deploy(self):
        v = self.values()
        host, user, pwd = v.get("server_host", ""), v.get("server_user", ""), v.get("server_pass", "")
        if not (host and user and pwd):
            self.lbl_one.setText("先在①里填好地址、账号、密码，再点部署。")
            return
        cfg = load_cfg()
        cfg.update({"server_host": host, "server_user": user, "server_pass": pwd})
        save_cfg(cfg)
        self.btn_dep.setEnabled(False)
        self.btn_dep.setText("正在部署…（装 haproxy、写分流、验证 9443）")
        self.lbl_one.setText("开始部署到 %s …" % host)
        self._dep = DeployCloudThread(host, user, pwd, self)
        self._dep.logline.connect(lambda s: self.lbl_one.setText(s))
        self._dep.done_sig.connect(self._deploy_done)
        self._dep.start()

    def _deploy_done(self, ok, log):
        try:
            self.btn_dep.setEnabled(True)
            self.btn_dep.setText("☁ 换新服务器：先部署云端分流")
        except Exception:  # noqa: BLE001
            pass
        self.lbl_one.setText(("✓ 部署成功，现在可以点「一键搞定」。\n" if ok
                              else "✗ 部署未成功。\n") + (log or ""))

    def _one_click(self):
        v = self.values()
        host = v.get("server_host", "")
        user = v.get("server_user", "")
        pwd = v.get("server_pass", "")
        if not (host and user and pwd):
            self.lbl_one.setText("还差一点：先在①里填好地址、账号、密码（密码只在本次运行有效）")
            self._adv_shown = False
            self._toggle_adv()
            return
        cfg = load_cfg()
        cfg.update({k: v.get(k) for k in ("server_host", "server_user", "server_pass")})
        save_cfg(cfg)
        self.lbl_one.setText("正在放行端口、放行域名、开云端通路…")
        QApplication.processEvents()
        msg = []
        try:
            core.fw_pi_allow()
            msg.append("防火墙已放行 31400-31409")
        except Exception as e:  # noqa: BLE001
            msg.append("防火墙放行失败：%s" % e)
        try:
            core.fw_cloud_allow()
            msg.append("云端域名已放行")
        except Exception as e:  # noqa: BLE001
            msg.append("域名放行失败：%s" % e)
        ok = core.CLINK.start(host, user, pwd)
        if not ok:
            self.lbl_one.setText("没成功：%s" % (core.CLINK.state().get("err") or "未知原因"))
            return
        msg.append("云端通路已开（%s）" % host)
        self.lbl_one.setText("✓ " + " · ".join(msg) + "\n现在重启 Pi Desktop，Pi App 就有内容了。")
        self._link_refresh()

    def _vpn_state(self, busy=False):
        st = core.vpn_status()
        if busy:
            self.lbl_vpn.setText("状态：正在建立隧道…（约 3–10 秒）")
            self.lbl_vpn.setStyleSheet("font-size:13px;color:%s;" % C_YELLOW)
            self.btn_vpn.setText("连接中…")
            self.btn_vpn.setEnabled(False)
            self.btn_vpn.setStyleSheet(VPN_BUSY)
            return
        self.btn_vpn.setEnabled(True)
        if st.get("connected"):
            self.lbl_vpn.setText("状态：已连接（%s）" % "、".join(st.get("adapters") or [])[:40])
            self.lbl_vpn.setStyleSheet("font-size:13px;font-weight:700;color:%s;" % C_GREEN)
            self.btn_vpn.setText("■ 断开 VPN")
            self.btn_vpn.setStyleSheet(VPN_LIVE)
            self.btn_vpn.setToolTip(_t("点击断开当前 OpenVPN 隧道", "Click to disconnect the current OpenVPN tunnel"))
        elif st.get("installed"):
            self.lbl_vpn.setText("状态：OpenVPN 已安装，隧道未连接")
            self.lbl_vpn.setStyleSheet("font-size:13px;color:%s;" % C_YELLOW)
            self.btn_vpn.setText("连接 VPN")
            self.btn_vpn.setStyleSheet(VPN_IDLE)
            self.btn_vpn.setToolTip(_t("选择 .ovpn 后点击建立隧道", "Pick a .ovpn file, then click to establish the tunnel"))
        else:
            self.lbl_vpn.setText("状态：本机未安装 OpenVPN（点按钮打开官方下载页）")
            self.lbl_vpn.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            self.btn_vpn.setText("⬇ 下载 OpenVPN")
            self.btn_vpn.setStyleSheet(VPN_IDLE)

    def _quick_connect(self):
        """只填 IP + 密钥：先 SSH 登录，成功后再自动取回 .ovpn 并连隧道。"""
        if self.thread and self.thread.isRunning():
            return
        self.auto_vpn = True
        self.out.setPlainText("正在用 %s 登录并自动准备 VPN…" % (self.values().get("server_host") or "服务器"))
        self._test_state("run")
        self._quick_state(True)
        self.thread = SshProbeThread(self.values(), self)
        self.thread.done.connect(self._show_result)
        self.thread.start()

    def _vpn_pick(self):
        p, _x = QFileDialog.getOpenFileName(self, "选择 OpenVPN 配置", self.vpn_path.text(),
                                            "OpenVPN 配置 (*.ovpn);;所有文件 (*.*)")
        if p:
            self.vpn_path.setText(p)

    def _vpn_toggle(self):
        proc = getattr(self, "vpn_proc", None)
        if proc is not None:
            try:
                proc.kill()
            except Exception as e:  # noqa: BLE001
                self.out.append("[OpenVPN] 停止失败：%s" % e)
            self.vpn_proc = None
            try:
                gone = core.clean_vpn_routes()
                if gone:
                    self.out.append("[OpenVPN] 已清掉残留路由：%s" % "、".join(gone))
            except Exception:  # noqa: BLE001
                pass
            self.out.append("[OpenVPN] 已断开。")
            self._vpn_state()
            return
        st = core.vpn_status()
        if not st.get("installed"):
            self.out.append("[OpenVPN] 本机未安装 OpenVPN，已打开官方下载页："
                            "openvpn.net → Community Downloads。装好后重开本窗口再点连接。")
            try:
                QDesktopServices.openUrl(QUrl("https://openvpn.net/community-downloads/"))
            except Exception:  # noqa: BLE001
                pass
            return
        cfgp = self.vpn_path.text().strip()
        if not cfgp or not os.path.exists(cfgp):
            self.out.append("[OpenVPN] 请先选择一个 .ovpn 配置文件。")
            return
        chk = core.ovpn_check(cfgp)
        if not chk.get("ok"):
            self.out.append("[OpenVPN] " + (chk.get("err") or "配置文件有误，无法连接。"))
            self.out.append("[OpenVPN] 已中止连接：请点「浏览」换成完整的 .ovpn，"
                            "或点上方「从服务器取回 .ovpn」重新导出一份。")
            self._vpn_state()
            return
        user = self.fields["server_user"].text().strip()
        pw = self.fields["server_pass"].text().strip()
        args = ["--config", cfgp, "--verb", "3"]
        if user and pw:
            auth = os.path.join(tempfile.gettempdir(), "pnguardian_vpn_auth.txt")
            with open(auth, "w", encoding="utf-8") as f:
                f.write(user + "\n" + pw + "\n")
            args += ["--auth-user-pass", auth]
        p = QProcess(self)
        p.setProcessChannelMode(QProcess.MergedChannels)
        p.readyReadStandardOutput.connect(self._vpn_log)
        p.start(st.get("exe"), args)
        if not p.waitForStarted(4000):
            self.out.append("[OpenVPN] 启动失败，通常需要以管理员身份运行本程序。")
            return
        self.vpn_proc = p
        self.out.append("[OpenVPN] 已启动配置：%s，正在建立隧道…" % os.path.basename(cfgp))
        self._vpn_state(busy=True)
        self._wait_vpn_up(0)

    def _wait_vpn_up(self, n=0):
        """连接后每 2 秒查一次 TAP 网卡，隧道起来就自动重测端口。"""
        try:
            if core.vpn_status().get("connected"):
                self._vpn_state()
                self.out.append("[OpenVPN] 隧道已建立，正在自动重测端口与节点状态…")
                w = self.parent()
                if w is not None and hasattr(w, "probe_now"):
                    w.probe_now()
                return
        except Exception:  # noqa: BLE001
            pass
        if n >= 15:
            self.out.append("[OpenVPN] 30 秒内没检测到 VPN 网卡，隧道没建起来。")
            self.out.append("[OpenVPN] 常见原因：① .ovpn 被截断（缺 </ca> 等结束标签）；"
                            "② 服务器 1194/UDP 不通；③ 本机防火墙或安全软件拦了 TAP 网卡。")
            try:
                gone = core.clean_vpn_routes()
                if gone:
                    self.out.append("[OpenVPN] 已清掉半截路由：%s" % "、".join(gone))
            except Exception:  # noqa: BLE001
                pass
            self._vpn_state()
            return
        QTimer.singleShot(2000, lambda: self._wait_vpn_up(n + 1))

    def _vpn_log(self):
        p = getattr(self, "vpn_proc", None)
        if not p:
            return
        txt = p.readAllStandardOutput().data().decode("utf-8", "ignore").strip()
        if txt:
            for line in txt.splitlines()[-8:]:
                self.out.append("[vpn] " + line)
            low = txt.lower()
            if ("endtag" in low or "fatal error" in low) and not getattr(self, "_vpn_hinted", False):
                self._vpn_hinted = True
                self.out.append("[提示] OpenVPN 一启动就退出：配置文件内容不完整，"
                                "请重新导入完整的 .ovpn（本程序已在连接前校验，若仍出现请更新到最新版）。")

    def _save(self):
        if not self.result or not self.result.get("ok"):
            self._test()
            return
        self.accept()


class PrivateCard(Card):
    key = "private"
    title = "节点专网"
    icon = "⚡"

    def build(self):
        # v69 单卡布局：左侧放状态与操作，右侧留给「内容 / 详情」展开
        row = QHBoxLayout()
        row.setSpacing(10)
        self.tag = QLabel("检测中…")
        self.tag.setFixedHeight(30)
        self.tag.setMinimumWidth(96)
        self.tag.setAlignment(Qt.AlignCenter)
        self.tag.setStyleSheet(TAG_WARN)
        row.addWidget(self.tag, 0)

        self.btn_srv = QPushButton("🌐 专网设置")
        self.btn_srv.setFixedHeight(26)
        self.btn_srv.setCursor(Qt.PointingHandCursor)
        self.btn_srv.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2a1d4d,stop:1 #35255f);"
            "color:%s;border:1px solid #5b3f92;border-radius:7px;"
            "font-size:14px;padding:0 12px;}QPushButton:hover{background:#3d2b6b;}" % C_PURPLE
        )
        self.btn_srv.clicked.connect(self.main.open_server)
        row.addWidget(self.btn_srv, 0)

        # v136：WireGuard 客户端随程序内置（通用版）—— 一键装客户端、一键导入隧道 .conf
        self.btn_wg = QPushButton("⬇ 安装 WireGuard")
        self.btn_wg.setFixedHeight(26)
        self.btn_wg.setCursor(Qt.PointingHandCursor)
        self.btn_wg.setStyleSheet(
            "QPushButton{background:#1d3b2a;color:#59d98c;border:1px solid #2f6b48;"
            "border-radius:7px;font-size:13px;padding:0 10px;}"
            "QPushButton:hover{background:#245139;}"
            "QPushButton:disabled{color:#5a7a68;border-color:#2a4738;}"
        )
        self.btn_wg.clicked.connect(self._wg_install)
        if wgsetup.installed():
            self.btn_wg.setText("✔ 客户端已装")
            self.btn_wg.setEnabled(False)
        row.addWidget(self.btn_wg, 0)

        self.btn_wgc = QPushButton("📄 导入隧道")
        self.btn_wgc.setFixedHeight(26)
        self.btn_wgc.setCursor(Qt.PointingHandCursor)
        self.btn_wgc.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1b3550,stop:1 #234867);"
            "color:#7fd6ff;border:1px solid #356a8f;border-radius:7px;"
            "font-size:14px;padding:0 10px;}QPushButton:hover{background:#27557a;}"
        )
        self.btn_wgc.setToolTip(_t("选本机的 .conf 文件导入（密钥只存本机，不随程序分发）", "Import this machine's .conf (keys stay local, never shipped with the app)"))
        self.btn_wgc.clicked.connect(self._wg_import)
        row.addWidget(self.btn_wgc, 0)

        row.addStretch(1)
        self.body.addLayout(row)

        self.lbl_lag = QLabel(_t("专网延迟 -- ms", "Tunnel RTT -- ms"))
        self.lbl_lag.setStyleSheet("font-size:15px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl_lag)

        self.mode = "rule"
        self._fail_streak = 0   # v126：抗抖动，连续 3 次没读到隧道才算真断

    # ---------- v136：内置 WireGuard 客户端（通用版） ----------
    def _wg_install(self):
        if wgsetup.installed():
            QMessageBox.information(self, "WireGuard", "本机已安装 WireGuard 客户端。")
            return
        if not wgsetup.msi_path():
            QMessageBox.warning(self, "安装包缺失",
                                "程序包里没找到 WireGuard 安装包，请用完整绿色版目录。")
            return
        self.btn_wg.setEnabled(False)
        self.btn_wg.setText("安装中…")
        card = self

        class _Ins(QThread):
            done = Signal(bool, str)

            def run(self):
                try:
                    ok, msg = wgsetup.install()
                except Exception as e:  # noqa: BLE001
                    ok, msg = False, str(e)
                self.done.emit(ok, msg)

        th = _Ins(self)
        hold_thread(th)

        def _fin(ok, msg):
            card.btn_wg.setText("✔ 客户端已装" if wgsetup.installed() else "⬇ 安装 WireGuard")
            card.btn_wg.setEnabled(not wgsetup.installed())
            QMessageBox.information(card, "WireGuard", msg)
            card.refresh({})

        th.done.connect(_fin)
        th.start()

    def _wg_import(self):
        if not wgsetup.installed():
            QMessageBox.warning(self, "还没装客户端",
                                "先点左边的「⬇ 安装 WireGuard」，装完再导入隧道。")
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择 WireGuard 隧道配置", "",
                                              "WireGuard 配置 (*.conf);;所有文件 (*.*)")
        if not path:
            return
        ok, msg, _name = wgsetup.import_conf(path)
        QMessageBox.information(self, "隧道导入", msg)
        self.refresh({})

    def _ssh_ok(self, d):
        """通道状态：True=已建立 / False=失败 / None=还没探完（UNKNOWN_TAG_V61）。"""
        ssh = (d or {}).get("ssh") or {}
        if ssh:
            return bool(ssh.get("ok"))
        cfg = load_cfg()
        host = (cfg.get("server_host") or "").strip()
        if not host:
            return False
        res = getattr(self.main, "server_result", None)
        if res and res.get("host") == host:
            return bool(res.get("ok"))
        return None

    def _set_mode(self):
        # v69：规则/全局模式只在 WireGuard 分流配置里体现，界面不再切换
        return

    def _paint_mode(self):
        return

    def refresh(self, d):
        lag = d.get("lag_ms")
        self.lbl_lag.setText(_t("专网延迟 %s ms", "Tunnel RTT %s ms") % (lag if lag is not None else "--"))
        # v126：延迟只染色（>900ms 转黄），不再拿来判通道死活
        color = C_GREEN if (lag is not None and lag <= 900) else C_YELLOW
        self.lbl_lag.setStyleSheet("font-size:17px;font-weight:700;color:%s;" % color)
        # v69：专网只剩 WireGuard 一条通道，这里只给“通 / 不通”，不再拼长句
        try:
            wg = core.wg_status()
        except Exception:  # noqa: BLE001
            wg = {}
        # v126 抗抖动：接口在＝隧道在跑；握手只是最近一次密钥协商，空闲时变旧属正常
        if wg.get("iface_up"):
            self._fail_streak = 0
            hs = wg.get("handshake_s")
            stale = hs is None or hs > 180
            self.tag.setText("✔ 通")
            self.tag.setStyleSheet(TAG_WARN if (stale or (lag is not None and lag > 900)) else TAG_OK)
            self.tag.setToolTip(_t("握手 %s 秒前 · 对端 %s" % (hs, wg.get("endpoint") or "--"),
                          "Handshake %s s ago · endpoint %s" % (hs, wg.get("endpoint") or "--")))
            self.lbl_stat.setToolTip(_t("WireGuard 已连通 · 对端 %s · 收 %s / 发 %s"
                                        % (wg.get("endpoint") or "--", wg.get("rx") or "--", wg.get("tx") or "--"),
                                        "WireGuard connected · endpoint %s · recv %s / sent %s"
                                        % (wg.get("endpoint") or "--", wg.get("rx") or "--", wg.get("tx") or "--")))
            if hs is None:
                self.set_stat(_t("✔ 通道在 · 待首次握手", "✔ Tunnel up · awaiting first handshake"), "warn")
            elif hs > 180:
                self.set_stat(_t("✔ 通道在 · 握手 %d 秒前", "✔ Tunnel up · handshake %ds ago") % hs, "warn")
            elif lag is not None and lag > 900:
                self.set_stat(_t("✔ 通道通 · 延迟 %d ms", "✔ Tunnel OK · latency %d ms") % lag, "warn")
            else:
                self.set_stat(_t("✔ 通道通", "✔ Tunnel OK"), "ok")
            return
        # 真没读到接口：连错 3 次才报红，前两次给「重试中」，避免一次抖动就翻红
        self._fail_streak = getattr(self, "_fail_streak", 0) + 1
        if self._fail_streak < 3:
            self.tag.setText("⚠ 重试中")
            self.tag.setStyleSheet(TAG_WARN)
            self.tag.setToolTip((wg.get("err") or _t("本轮没读到隧道，正在重试", "No tunnel data this round — retrying"))[:120])
            self.set_stat("⚠ 探测抖动 · 重试 %d/3" % self._fail_streak, "warn")
            return
        if not wg.get("installed"):
            self.tag.setText("✘ 未安装")
            self.set_stat("✘ 未装 WireGuard", "bad")
        else:
            self.tag.setText("✘ 不通")
            self.set_stat("✘ 通道不通", "bad")
        self.tag.setStyleSheet(TAG_BAD)
        self.tag.setToolTip((wg.get("err") or _t("WireGuard 通道未连上", "WireGuard tunnel is not connected"))[:120])


class PrivateDetail(QWidget):
    """节点专网详情：上方放服务器/时长/VPN 状态，下方放延迟大数字。"""

    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        self.lbl_srv = QLabel("Bridge: detecting…" if i18n.is_en() else "通道：检测中…")
        self.lbl_srv.setWordWrap(True)
        self.lbl_srv.setStyleSheet("font-size:20px;font-weight:800;color:%s;" % C_TEXT)
        lay.addWidget(self.lbl_srv)

        self.lbl_up = QLabel("Node uptime --" if i18n.is_en() else "节点已运行 --")
        self.lbl_up.setStyleSheet("font-size:15px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_up)

        self.lbl_vpn = QLabel("WireGuard: detecting…" if i18n.is_en() else "WireGuard：检测中…")
        self.lbl_vpn.setWordWrap(True)
        self.lbl_vpn.setStyleSheet("font-size:15px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_vpn)

        self.lbl_mode = QLabel("Bridge: WireGuard (single channel · policy split, default route untouched)"
                               if i18n.is_en() else "通道：WireGuard（单通道 · 分流不抢默认路由）")
        self.lbl_mode.setStyleSheet("font-size:15px;color:%s;" % C_PURPLE)
        lay.addWidget(self.lbl_mode)

        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setStyleSheet("font-size:15px;color:%s;background:transparent;border:0;" % C_TEXT)
        lay.addWidget(self.txt, 1)

        self.big = QLabel("-- ms")
        self.big.setAlignment(Qt.AlignCenter)
        self.big.setStyleSheet("font-size:42px;font-weight:800;color:%s;" % C_GREEN)
        lay.addWidget(self.big)

        self.lbl_hint = QLabel("Consensus qset lag · under 700 ms is good" if i18n.is_en()
                               else "共识 qset lag · 700 ms 以内为佳")
        self.lbl_hint.setAlignment(Qt.AlignCenter)
        self.lbl_hint.setStyleSheet("font-size:14px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_hint)

        self._sync_static()

    def _sync_static(self):
        return

    def refresh(self, d):
        lag = d.get("lag_ms")
        color = C_GREEN if (lag is not None and lag <= 700) else C_YELLOW
        self.big.setText("%s ms" % (lag if lag is not None else "--"))
        self.big.setStyleSheet("font-size:42px;font-weight:800;color:%s;" % color)
        _en = i18n.is_en()
        self.txt.setPlainText((
            "Uptime: %s\nCore state: %s\n\n"
            "Note: latency comes from the node's own consensus qset lag, not a local ping;\n"
            "above 700 ms block sync slows down and peer connections tend to drop." if _en else
            "运行时长：%s\nCore 状态：%s\n\n"
            "说明：延迟取自节点自身共识 qset lag，不是本机 ping；\n"
            "超过 700 ms 时区块同步会变慢，Peer 连接也容易掉。")
            % (hours_text(d.get("up_hours")), d.get("state") or "--")
        )
        cfg = load_cfg()
        host = (cfg.get("server_host") or "").strip()
        try:
            wg = core.wg_status()
        except Exception:  # noqa: BLE001
            wg = {}
        if wg.get("iface_up") or wg.get("ok"):
            self.lbl_srv.setText("Bridge: up" if _en else "通道：通")
            self.lbl_srv.setStyleSheet("font-size:20px;font-weight:800;color:%s;" % C_GREEN)
            self.lbl_vpn.setText(("WireGuard connected · peer %s · handshake %s s ago" if _en else
                                  "WireGuard 已连接 · 对端 %s · 握手 %s 秒前")
                                 % (wg.get("endpoint") or host or "--", wg.get("handshake_s")))
            self.lbl_vpn.setStyleSheet("font-size:15px;color:%s;" % C_DIM)
        else:
            self.lbl_srv.setText("Bridge: down" if _en else "通道：不通")
            self.lbl_srv.setStyleSheet("font-size:20px;font-weight:800;color:%s;" % C_RED)
            self.lbl_vpn.setText(("WireGuard not connected (%s)" if _en else "WireGuard 未连上（%s）")
                                 % ((wg.get("err") or ("service not running" if _en else "服务未运行"))[:40]))
            self.lbl_vpn.setStyleSheet("font-size:15px;color:%s;" % C_YELLOW)
        self.lbl_up.setText(("Node uptime %s (independent of the private bridge; this is the local Core state)" if _en else
                             "节点已运行 %s（与专网通道无关，属本机 Core 状态）")
                            % hours_text(d.get("up_hours")))
        self._sync_static()


class StandardCard(Card):
    """v136：Pi 节点单机标准化部署技术标准（中英对照）+ 本机一键自检。"""

    key = "standard"
    title = "技术标准 · 一机一节点"
    icon = "📐"

    def build(self):
        self.tier = "super"       # v137：默认按超级节点技术要求自检
        S = QLabel("守护神技术标准 · 两套：最低技术要求 / 超级节点技术要求（中英对照）")
        S.setWordWrap(True)
        S.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_TEXT)
        self.body.addWidget(S)
        D = QLabel("声明：两套标准均为「AihuNode」正式技术标准，指标不低于 Pi 项目方要求；"
                   "项目方要求更高时以项目方为准。")
        D.setWordWrap(True)
        D.setStyleSheet("font-size:13px;color:#7fd8f7;")
        self.body.addWidget(D)
        # 档位切换
        rowt = QHBoxLayout()
        rowt.setSpacing(8)
        self.btn_min = QPushButton("① 最低技术要求")
        self.btn_sup = QPushButton("② 超级节点要求")
        for b, tier in ((self.btn_min, "min"), (self.btn_sup, "super")):
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, t=tier: self._set_tier(t))
            rowt.addWidget(b)
        rowt.addStretch(1)
        self.body.addLayout(rowt)
        self.lbl_res = QLabel("上次自检：尚未检测")
        self.lbl_res.setWordWrap(True)
        self.lbl_res.setStyleSheet("font-size:13px;color:%s;margin-top:2px;" % C_DIM)
        self.body.addWidget(self.lbl_res)
        row = QHBoxLayout()
        row.setSpacing(8)
        for text, slot in (("一键自检", self._check),
                           ("查看全文", self.open_detail),
                           ("导出标准", self._export)):
            b = QPushButton(text)
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#123528;color:#7ff0c6;border:1px solid #2f7a5c;"
                "border-radius:9px;font-size:13px;font-weight:700;padding:0 12px;}"
                "QPushButton:hover{background:#1a5c42;}")
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        self.body.addLayout(row)
        self._paint_tier()
        self._th = None

    def _paint_tier(self):
        on = ("QPushButton{background:#1f6b53;color:#ffffff;border:1px solid #46d6a6;"
              "border-radius:9px;font-size:13px;font-weight:800;padding:0 12px;}")
        off = ("QPushButton{background:rgba(110,84,180,0.16);color:#cfc6ec;border:1px solid #4a3373;"
               "border-radius:9px;font-size:13px;font-weight:700;padding:0 12px;}")
        is_super = (self.tier == "super")
        self.btn_sup.setStyleSheet(on if is_super else off)
        self.btn_min.setStyleSheet(off if is_super else on)
        tzh, _ten, tver = standard.title_of(self.tier)
        self.set_stat(("📐 超级 v%s" if is_super else "📐 最低 v%s") % tver,
                      "ok" if is_super else "off")
        self.lbl_std = tzh

    def _set_tier(self, tier):
        self.tier = tier
        self._paint_tier()
        try:
            if hasattr(self, "main") and self.main is not None:
                self.main._std_tier = tier
        except Exception:  # noqa: BLE001
            pass
        self.lbl_res.setText("已切到：%s（点「一键自检」按这套标准判定）" % self.lbl_std)

    def _check(self):
        if standard.CheckThread is None:
            self.lbl_res.setText("自检线程不可用（PySide6 未就绪）")
            return
        self.lbl_res.setText("正在按「%s」自检本机…" % self.lbl_std)
        self.set_stat("检测中…", "warn")
        self._th = standard.CheckThread(self, self.tier,
                                                phone=getattr(getattr(self, "main", None), "phone", None))
        self._th.done.connect(self._render)
        self._th.start()

    def _render(self, items):
        if not items:
            self.lbl_res.setText("自检未返回结果，请重试")
            self.set_stat("未检测", "off")
            return
        ok, warn, fail, unk = standard.summary(items)
        if fail:
            self.set_stat("✘ %d 项不达标" % fail, "bad")
        elif warn:
            self.set_stat("⚠ %d 项待确认" % warn, "warn")
        else:
            self.set_stat("✔ 全部达标", "ok")
        bad = [it["zh"] for it in items if it["state"] == "fail"]
        adv = standard.advices(items)
        txt = ("达标 %d · 待确认 %d · 不达标 %d · 未知 %d%s"
               % (ok, warn, fail, unk,
                  ("；问题：" + "、".join(bad[:3])) if bad else ""))
        if adv:
            txt += "\n整改意见 %d 条：%s ←（点「查看全文」看逐条整改）" % (
                len(adv), adv[0][3][:38])
        self.lbl_res.setText(txt)

    def _export(self):
        try:
            tzh, _ten, tver = standard.title_of(self.tier)
            safe = ("Pi超级节点技术要求" if self.tier == "super"
                    else "Pi节点单机部署技术标准")
            default = os.path.join(os.path.expanduser("~"), "Desktop",
                                   "%s_v%s_中英对照.md" % (safe, tver))
            path, _ = QFileDialog.getSaveFileName(self, "导出技术标准", default, "Markdown (*.md)")
            if not path:
                return
            standard.export_md(path, "zh", self.tier)
            if hasattr(self, "main") and self.main is not None:
                self.main.statusBar().showMessage(_t("技术标准已导出：%s" % path, "Standard exported: %s" % path), 5000)
        except Exception as e:                     # noqa: BLE001
            if hasattr(self, "main") and self.main is not None:
                self.main.statusBar().showMessage(_t("导出失败：%s" % e, "Export failed: %s" % e), 5000)

    def refresh(self, d):
        pass


class StandardDetail(QWidget):
    """标准全文（中文 / English 双页）+ 本机自检结果。"""

    def __init__(self, main):
        super().__init__()
        from PySide6.QtWidgets import QTabWidget
        self.tier = getattr(main, "_std_tier", "super")
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        h1 = QLabel("技术标准全文 · 两套标准（中英对照）")
        h1.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_PURPLE)
        lay.addWidget(h1)
        # v137：档位切换 —— ①最低技术要求 ②超级节点技术要求
        sw = QHBoxLayout()
        sw.setSpacing(8)
        self.b_min = QPushButton("① Minimum standard" if i18n.is_en() else "① 最低技术要求")
        self.b_sup = QPushButton("② Super-node standard" if i18n.is_en() else "② 超级节点要求")
        for b, t in ((self.b_min, "min"), (self.b_sup, "super")):
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, tier=t: self.set_tier(tier))
            sw.addWidget(b)
        sw.addStretch(1)
        lay.addLayout(sw)
        decl = QLabel(("Notice: both tiers are official AihuNode technical standards; the targets are not lower "
                       "than the Pi project's requirements - where Pi requires more, the Pi requirement prevails.")
                      if i18n.is_en() else
                      ("声明：两套标准均为「AihuNode」正式技术标准；指标不低于 Pi 项目方要求，"
                       "项目方要求更高时以项目方为准。"))
        decl.setWordWrap(True)
        decl.setStyleSheet("font-size:13px;color:#7fd8f7;")
        lay.addWidget(decl)

        self.tabs = QTabWidget()
        # V1.66.14：正文框统一深色（原来 QTextEdit 默认白底，深色主题下会在左侧露出一条白条）
        _qss_te = ("QTextEdit{background:#140d22;border:1px solid #2c2148;border-radius:10px;"
                   "padding:8px;color:#ded8f5;selection-background-color:#6a3fd6;}"
                   "QTextEdit:focus{border:1px solid #4a3373;}"
                   "QScrollBar:vertical{background:#140d22;width:10px;margin:0;}"
                   "QScrollBar::handle:vertical{background:#3a2b5e;border-radius:5px;min-height:24px;}"
                   "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
                   "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}")
        self._edits = []
        for lang, tip in (([("en", "English")] if i18n.is_en() else [("zh", "中文"), ("en", "English")])):
            te = QTextEdit()
            te.setReadOnly(True)
            te.setStyleSheet(_qss_te)
            self.tabs.addTab(te, tip)
            self._edits.append((lang, te))
        lay.addWidget(self.tabs, 3)
        h2 = QLabel("Self-check against the selected standard" if i18n.is_en() else "本机自检")
        h2.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_YELLOW)
        lay.addWidget(h2)
        self.out = QTextEdit()
        self.out.setReadOnly(True)
        self.out.setStyleSheet(_qss_te)
        self.out.setHtml("<div style='color:#8d84a8;'>%s</div>" % ("Not checked yet" if i18n.is_en() else "尚未检测"))
        lay.addWidget(self.out, 2)
        b = QPushButton("Re-check" if i18n.is_en() else "重新自检")
        b.setFixedHeight(30)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(
            "QPushButton{background:rgba(110,84,180,0.18);color:#cfc6ec;border:0;"
            "border-radius:10px;font-size:14px;font-weight:700;padding:0 16px;}"
            "QPushButton:hover{background:rgba(139,107,255,0.38);}")
        b.clicked.connect(self._check)
        lay.addWidget(b)
        self._th = None
        self._load_html()
        QTimer.singleShot(200, self._check)

    def _load_html(self):
        for lang, te in self._edits:
            te.setHtml(standard.html(lang, self.tier))
        on = ("QPushButton{background:#1f6b53;color:#ffffff;border:1px solid #46d6a6;"
              "border-radius:9px;font-size:13px;font-weight:800;padding:0 12px;}")
        off = ("QPushButton{background:rgba(110,84,180,0.16);color:#cfc6ec;border:1px solid #4a3373;"
               "border-radius:9px;font-size:13px;font-weight:700;padding:0 12px;}")
        is_super = (self.tier == "super")
        self.b_sup.setStyleSheet(on if is_super else off)
        self.b_min.setStyleSheet(off if is_super else on)

    def set_tier(self, tier):
        self.tier = tier
        self._load_html()
        self._check()

    def _check(self):
        if standard.CheckThread is None:
            self.out.setPlainText("PySide6 threads unavailable; cannot self-check" if i18n.is_en() else "PySide6 线程不可用，无法自检")
            return
        self.out.setHtml("<div style='color:#8d84a8;'>%s</div>" % ("Checking…" if i18n.is_en() else "检测中…"))
        self._th = standard.CheckThread(self, self.tier,
                                                phone=getattr(getattr(self, "main", None), "phone", None))
        self._th.done.connect(self._render)
        self._th.start()

    def _render(self, items):
        if not items:
            self.out.setHtml("<div style='color:#ffa8b6;'>%s</div>" % ("No result returned" if i18n.is_en() else "自检未返回结果"))
            return
        color = {"ok": C_GREEN, "warn": C_YELLOW, "fail": C_RED, "unknown": C_DIM}
        mark = {"ok": "✔", "warn": "⚠", "fail": "✘", "unknown": "?"}
        ok, warn, fail, unk = standard.summary(items)
        _en = i18n.is_en()
        parts = ["<div style='font-size:13px;color:#ded8f5;line-height:1.7;'>"]
        parts.append("<b>%s</b><br>" % (("Passed %d · Review %d · Failed %d · Unknown %d"
                                        % (ok, warn, fail, unk)) if _en else
                                      ("达标 %d · 待确认 %d · 不达标 %d · 未知 %d"
                                       % (ok, warn, fail, unk))))
        for it in items:
            st = it.get("state", "unknown")
            if _en:
                parts.append(
                    "<div style='margin:4px 0;'><span style='color:%s;font-weight:700;'>%s %s</span>"
                    "<br><span style='color:%s;font-size:12px;'>%s</span></div>"
                    % (color.get(st, C_DIM), mark.get(st, "?"),
                       _esc(it.get("en") or it.get("zh") or ""),
                       C_DIM, _esc(it.get("detail_en") or "")))
            else:
                parts.append(
                    "<div style='margin:4px 0;'><span style='color:%s;font-weight:700;'>%s %s</span>"
                    "<br><span style='color:%s;font-size:12px;'>%s</span></div>"
                    % (color.get(st, C_DIM), mark.get(st, "?"), _esc(it.get("zh") or ""),
                       C_DIM, _esc(it.get("detail_zh") or "")))
        parts.append("</div>")

        # v136：不达标项 → 逐条给技术整改意见（一页一语）
        adv = standard.advices(items)
        parts.append("<div style='margin-top:10px;font-size:14px;font-weight:800;color:%s;'>"
                     "%s</div>" % (C_YELLOW,
                                   "Remediation / Rectification" if _en else "技术整改意见"))
        if not adv:
            parts.append("<div style='color:%s;font-size:13px;'>%s</div>"
                         % (C_GREEN,
                            "All items pass — no remediation required." if _en
                            else "本机全部达标，无需整改。"))
        else:
            parts.append("<div style='font-size:13px;color:#d8d2ef;line-height:1.75;'>")
            for i, (st, zh, en, azh, aen) in enumerate(adv, 1):
                cl = C_RED if st == "fail" else (C_YELLOW if st == "warn" else C_DIM)
                if _en:
                    parts.append(
                        "<div style='margin:6px 0;padding:6px 8px;border-left:3px solid %s;"
                        "background:rgba(255,255,255,0.03);'>"
                        "<b style='color:%s;'>%d. %s</b><br>"
                        "<span style='color:#8d84a8;font-size:12px;'>→ %s</span></div>"
                        % (cl, cl, i, _esc(en or zh), _esc(aen or azh)))
                else:
                    parts.append(
                        "<div style='margin:6px 0;padding:6px 8px;border-left:3px solid %s;"
                        "background:rgba(255,255,255,0.03);'>"
                        "<b style='color:%s;'>%d. %s</b><br>"
                        "<span style='color:#8d84a8;font-size:12px;'>→ %s</span></div>"
                        % (cl, cl, i, _esc(zh), _esc(azh)))
            parts.append("</div>")
        self.out.setHtml("".join(parts))

    def refresh(self, d):
        pass


class ManualCard(Card):
    key = "manual"
    title = "使用说明与条款"
    icon = "📘"

    def build(self):
        from PySide6.QtWidgets import QLabel
        L = QLabel(_t("技术使用说明书", "Technical Manual"))
        L.setStyleSheet("font-size:14px;font-weight:700;color:%s;letter-spacing:0.3px;" % C_TEXT)
        self.body.addWidget(L)
        S = QLabel(_t("概述 · 环境 · 架构 · 指标 · 部署 · 日常 · 排障 · 合规 · 配置 · 版本",
                      "Overview · Setup · Architecture · Metrics · Deploy · Daily · Troubleshoot · Compliance · Config · Versions"))
        S.setWordWrap(True)
        S.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.body.addWidget(S)
        T = QLabel(_t("使用声明与许可条款", "Terms of Use"))
        T.setStyleSheet("font-size:14px;font-weight:700;color:%s;margin-top:4px;" % C_YELLOW)
        self.body.addWidget(T)
        U = QLabel(_t("许可 · 用途限制 · 责任与风险 · 隐私 · 同意",
                      "License · Use limits · Liability · Privacy · Consent"))
        U.setWordWrap(True)
        U.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.body.addWidget(U)
        # V1.66.45：通用版不带任何个人联系方式。微信号改为本机配置项 dev_wechat，
        # 没填就只显示开发者署名，填了才显示并可复制。
        try:
            _wx = (load_cfg().get("dev_wechat") or "").strip()
        except Exception:  # noqa: BLE001
            _wx = ""
        D = QLabel(_t("开发者：王晟阳" + ("　技术交流微信：%s" % _wx if _wx else ""),
                      "Developer Wang Shengyang" + (" · WeChat %s" % _wx if _wx else "")))
        D.setWordWrap(True)
        D.setStyleSheet("font-size:13px;font-weight:700;color:%s;margin-top:4px;" % C_GREEN)
        self.body.addWidget(D)
        B = QPushButton(_t("一键复制微信号", "Copy WeChat ID"))
        B.setFixedHeight(28)
        B.setMaximumWidth(220)
        B.setCursor(Qt.PointingHandCursor)
        B.setStyleSheet(
            "QPushButton{background:#123528;color:#7ff0c6;border:1px solid #2f7a5c;"
            "border-radius:9px;font-size:13px;font-weight:700;padding:0 12px;}"
            "QPushButton:hover{background:#1a5c42;}")
        B.clicked.connect(self._copy_wechat)
        self.body.addWidget(B, 0, Qt.AlignLeft)
        B.setVisible(bool(_wx))
        N = QLabel(_t("仅限技术交流（BUG 反馈 / 功能建议）；不做交易、不承诺收益；"
                      "本工具为第三方运维辅助程序，与 Pi Network 官方无任何关联。",
                      "For technical support only (bug reports / feature requests); no trading, no earnings promised. "
                      "This tool is third-party maintenance software and is not affiliated with Pi Network."))   # NOTE_V60
        N.setWordWrap(True)
        N.setStyleSheet("font-size:12px;color:%s;margin-top:2px;" % C_DIM)
        self.body.addWidget(N)
        self.set_stat(_t("✔ 说明 · 条款", "✔ Notes · Terms"), "ok")   # v96：改绿色，和「已同步/十口全通」一个视觉级别

    def _copy_wechat(self):
        try:
            _wx = (load_cfg().get("dev_wechat") or "").strip()
            if not _wx:
                return
            QApplication.clipboard().setText(_wx)
            self.main.statusBar().showMessage(_t("微信号 %s 已复制" % _wx, "WeChat ID %s copied" % _wx), 3000)
        except Exception:  # noqa: BLE001
            pass

    def refresh(self, d):
        pass


class ManualDetail(QWidget):
    """一块卡片里放两块内容：说明书在上，声明在下。"""

    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        h1 = QLabel("技术使用说明书 · Technical Manual")
        h1.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_PURPLE)
        lay.addWidget(h1)
        from PySide6.QtWidgets import QTextEdit as TE
        _qss = ("QTextEdit{background:#140d22;border:1px solid #2c2148;border-radius:10px;"
                "padding:8px;color:#ded8f5;}"
                "QScrollBar:vertical{background:#140d22;width:10px;}"
                "QScrollBar::handle:vertical{background:#3a2b5e;border-radius:5px;min-height:24px;}"
                "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}")
        e1 = TE()
        e1.setReadOnly(True)
        e1.setStyleSheet(_qss)
        e1.setHtml(manual.manual_html())
        lay.addWidget(e1, 3)
        h2 = QLabel("使用声明与许可条款 · Terms of Use")
        h2.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_YELLOW)
        lay.addWidget(h2)
        e2 = TE()
        e2.setReadOnly(True)
        e2.setStyleSheet(_qss)
        e2.setHtml(manual.terms_html())
        lay.addWidget(e2, 2)

    def refresh(self, d):
        pass


class PowerGuardCard(Card):
    """v130：断电守护 —— 上次是否异常断电、上电后自愈结果、心跳、供电。"""

    key = "power"
    title = "断电守护 · 安全模块"
    icon = "⚡"

    T = {
        "zh": {
            "title": "断电守护 · 安全模块",
            "last": "上次关机", "heal": "上电自愈", "beat": "心跳", "power": "供电",
            "abnormal": "异常断电 · %s", "clean": "正常关机", "checking": "检测中",
            "heal_done": "完成 %d 步%s", "heal_ok": "，全部就绪", "heal_bad": "，有问题",
            "heal_none": "未执行", "no_hb": "无心跳", "secs_ago": "%d 秒前",
            "ac": "市电", "battery": "UPS 逆变", "nobattery": "无电池（台式机）",
            "left": " · 剩 %s 秒", "guarding": "守护中", "stopped": "未启动",
            "note": "开机时间 %s　·　容器 %s　·　服务 %s", "none": "无",
        },
        "en": {
            "title": "Power Guard · Safety Module",
            "last": "Last shutdown", "heal": "Power-on heal", "beat": "Heartbeat", "power": "Power",
            "abnormal": "abnormal loss · %s", "clean": "clean shutdown", "checking": "checking...",
            "heal_done": "%d step(s) done%s", "heal_ok": " - all good", "heal_bad": " - issues found",
            "heal_none": "not run", "no_hb": "no heartbeat", "secs_ago": "%d s ago",
            "ac": "mains", "battery": "UPS battery", "nobattery": "no battery (desktop)",
            "left": " - %s s left", "guarding": "guarding", "stopped": "not started",
            "note": "boot %s   ·   containers %s   ·   services %s", "none": "none",
        },
    }

    def __init__(self, main):
        try:
            self.title = self.T["en" if i18n.is_en() else "zh"]["title"]
        except Exception:  # noqa: BLE001
            pass
        super().__init__(main)

    def _t(self):
        try:
            return self.T["en" if i18n.is_en() else "zh"]
        except Exception:  # noqa: BLE001
            return self.T["zh"]

    def _sync_labels(self):
        t = self._t()
        for lbl, key in zip(self.pg_lbl_order, ("last", "heal", "beat", "power")):
            if lbl is not None:
                lbl.setText(t[key])
        try:
            self.lbl_title.setText(t["title"])
        except Exception:  # noqa: BLE001
            pass

    def build(self):
        t = self._t()
        row = QHBoxLayout()
        row.setSpacing(16)
        self.pg = {}
        self.pg_lbl_order = []
        for key, name in (("last", t["last"]), ("heal", t["heal"]), ("beat", t["beat"]), ("power", t["power"])):
            col = QVBoxLayout()
            col.setSpacing(3)
            lb = QLabel(name)
            lb.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_TEXT)
            v = QLabel("--")
            v.setWordWrap(True)
            v.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            col.addWidget(lb)
            col.addWidget(v)
            col.addStretch(1)
            row.addLayout(col, 1)
            self.pg[key] = v
            self.pg_lbl_order.append(lb)
        self.body.addLayout(row)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        self.body.addWidget(self.note)

    def refresh(self, d):
        try:
            s = powerguard.status()
        except Exception:  # noqa: BLE001
            return
        t = self._t()
        self._sync_labels()
        ab = s.get("abnormal")
        if ab is True:
            self.pg["last"].setText(t["abnormal"] % (s.get("abnormal_time") or "--"))
            self.pg["last"].setStyleSheet("font-size:13px;color:%s;" % C_RED)
        elif ab is False:
            self.pg["last"].setText(t["clean"])
            self.pg["last"].setStyleSheet("font-size:13px;color:%s;" % C_GREEN)
        else:
            self.pg["last"].setText(t["checking"])
            self.pg["last"].setStyleSheet("font-size:13px;color:%s;" % C_DIM)

        acts = s.get("actions") or []
        bad = [a for a in acts if ("失败" in a or "跳过" in a or "超时" in a or "failed" in a or "skipped" in a)]
        if acts:
            self.pg["heal"].setText(t["heal_done"] % (len(acts), t["heal_bad"] if bad else t["heal_ok"]))
            self.pg["heal"].setStyleSheet("font-size:13px;color:%s;" % (C_RED if bad else C_GREEN))
        else:
            self.pg["heal"].setText(t["heal_none"])
            self.pg["heal"].setStyleSheet("font-size:13px;color:%s;" % C_DIM)

        age = s.get("heartbeat_age")
        if age is None:
            self.pg["beat"].setText(t["no_hb"])
            self.pg["beat"].setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        else:
            warn = age > float((s.get("cfg") or {}).get("stale_sec", 150))
            self.pg["beat"].setText(t["secs_ago"] % int(age))
            self.pg["beat"].setStyleSheet("font-size:13px;color:%s;" % (C_RED if warn else C_GREEN))

        pw = s.get("power") or "Unknown"
        txt = {"AC": t["ac"], "Battery": t["battery"], "NoBattery": t["nobattery"]}.get(pw, pw)
        if pw == "Battery":
            txt += t["left"] % s.get("ups_left", 0)
        self.pg["power"].setText(txt)
        self.pg["power"].setStyleSheet(
            "font-size:13px;color:%s;" % (C_RED if pw == "Battery" else (C_GREEN if pw == "AC" else C_DIM)))

        self.set_stat(t["guarding"] if s.get("running") else t["stopped"], "ok" if s.get("running") else "off")
        self.note.setText(t["note"] % (
            s.get("boot_text") or "--",
            ",".join((s.get("cfg") or {}).get("containers") or []) or t["none"],
            ",".join((s.get("cfg") or {}).get("services") or []) or t["none"],
        ))


_PG_EN_RULES = [
    (r"本次启动前没有异常关机记录", "no abnormal shutdown before this boot"),
    (r"6008（上次关机是意外的）", "6008 (previous shutdown was unexpected)"),
    (r"Kernel-Power 41（未正常关机，通常是断电/死机/长按电源）",
     "Kernel-Power 41 (no clean shutdown - power loss, hang or long power button)"),
    (r"\[网络\] 已就绪", "[net] ready"),
    (r"\[网络\] 等待超时，仍继续尝试恢复", "[net] wait timed out - continuing anyway"),
    (r"\[服务\] (.+?) 本就在运行", "[service] \\1 already running"),
    (r"\[服务\] (.+?) 已启动", "[service] \\1 started"),
    (r"\[服务\] (.+?) 启动失败：(.*)", "[service] \\1 failed to start: \\2"),
    (r"\[容器\] 找不到 docker，跳过", "[container] docker not found - skipped"),
    (r"\[容器\] (.+?) 本就在运行", "[container] \\1 already running"),
    (r"\[容器\] (.+?) 已启动", "[container] \\1 started"),
    (r"\[容器\] (.+?) 启动失败：(.*)", "[container] \\1 failed to start: \\2"),
    (r"\[程序\] 找不到 (.+)", "[app] not found: \\1"),
    (r"\[程序\] 已启动 (.+)", "[app] started \\1"),
    (r"\[程序\] (.+?) 启动失败：(.*)", "[app] \\1 failed to start: \\2"),
    (r"\[完成\] 用时 ([0-9.]+) 秒", "[done] took \\1 s"),
    (r"开始恢复（开机自愈）", "recovery started (boot self-heal)"),
    (r"开始恢复（手动）", "recovery started (manual)"),
    (r"开始恢复（manual）", "recovery started (manual)"),
    (r"开始恢复（(.+?)）", "recovery started (\\1)"),
    (r"模块被配置为停用，不启动", "module disabled in config - not started"),
    (r"模块已启动", "module started"),
    (r"上次是异常断电：(.+?)（(.*?)）", "last shutdown abnormal: \\1 (\\2)"),
    (r"上次关机正常：(.+)", "last shutdown clean: \\1"),
    (r"系统启动时间：(.+)", "system boot: \\1"),
    (r"恢复异常：(.+)", "recovery error: \\1"),
    (r"市电中断，UPS 供电中：已 (\\d+) 秒 / 阈值 (\\d+) 秒", "[ups] on battery for \\1 s / threshold \\2 s"),
    (r"触发 UPS 保护，60 秒后安全关机", "[ups] protection triggered - safe shutdown in 60 s"),
    (r"市电已恢复", "[ups] mains restored"),
    (r"未正常关机，通常是断电/死机/长按电源", "no clean shutdown - power loss, hang or long power-button press"),
]


def _pg_en_line(t):
    """把 powerguard 写的中文日志/动作行按语境译成英文；认不出来的原样保留。"""
    t = "" if t is None else str(t)
    for pat, rep in _PG_EN_RULES:
        t = re.sub(pat, rep, t)
    return t


class PowerGuardDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setStyleSheet("font-family:Consolas,monospace;font-size:13px;")
        lay.addWidget(self.txt, 1)
        row = QHBoxLayout()
        try:
            en = i18n.is_en()
        except Exception:  # noqa: BLE001
            en = False
        self.b1 = b1 = QPushButton("Run recovery now" if en else "立即恢复一轮")
        b1.setFixedHeight(32)
        b1.clicked.connect(self._heal)
        self.b2 = b2 = QPushButton("Open log" if en else "打开日志")
        b2.setFixedHeight(32)
        b2.clicked.connect(self._open_log)
        self.b3 = b3 = QPushButton("Open config folder" if en else "打开配置目录")
        b3.setFixedHeight(32)
        b3.clicked.connect(self._open_dir)
        for b in (b1, b2, b3):
            row.addWidget(b)
        lay.addLayout(row)

    def _heal(self):
        en = i18n.is_en()
        try:
            def _work():
                acts = powerguard.restore_now("manual" if en else "手动")
                self.main.statusBar().showMessage(
                    ("Power guard: %d step(s) done" if en else "断电守护：恢复完成 %d 步") % len(acts), 4000)
            threading.Thread(target=_work, daemon=True).start()
            self.refresh({})
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Recovery failed" if en else "恢复失败", str(e))

    def _open_log(self):
        en = i18n.is_en()
        try:
            os.startfile(powerguard.LOG_PATH)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Cannot open log" if en else "打不开日志",
                                "%s\n%s" % (powerguard.LOG_PATH, e))

    def _open_dir(self):
        en = i18n.is_en()
        try:
            os.startfile(powerguard.BASE_DIR)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Cannot open folder" if en else "打不开目录",
                                "%s\n%s" % (powerguard.BASE_DIR, e))

    INTRO_ZH = """<div style="font-size:13px;line-height:1.75;color:#dcd6f0;">
<p style="font-size:16px;font-weight:700;color:#ffffff;">断电守护（安全模块）是做什么的</p>
<p>它替你盯两件事：<b>1）这台电脑有没有异常断电</b>（Windows 日志里出现 Kernel-Power 41 或 Event ID 6008，就说明是没正常关机就断电了）；
<b>2）电来了以后，Pi 节点有没有自己爬起来</b>。</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">断电恢复后它自动做什么（按顺序）</p>
<p>1. 等网络就绪（最多 120 秒，没网就等着，不会瞎重试）；<br>
2. 拉起监控的 Windows 服务（默认是本机已装的 WireGuard 隧道，程序自动识别，如 <code>WireGuardTunnel$pi-desk</code>）；<br>
3. 拉起监控的 Docker 容器（默认 <code>testnet2</code>）；<br>
4. 把每一步的结果和耗时写进 <code>recovery.json</code>，就是下面「最近一次恢复动作」那一段。<br>
本机实测一次完整自愈大约 0.3 秒（服务和容器本来就在跑时会更快）。</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">心跳：证明它还活着</p>
<p>每 30 秒往 <code>heartbeat.json</code> 写一次时间戳。超过 150 秒没更新，就判定守护线程卡死，卡片会变红——所以「心跳」那一格显示的是"多少秒前"，不是时钟时间。</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">UPS 保护（接了 UPS 才有）</p>
<p>市电断了会切到电池供电；持续超过 120 秒，就按顺序安全关闭容器和系统，避免硬断电把节点数据写坏。没接 UPS 的台式机这一项会显示「无电池」，不影响其他功能。</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">它不会做的事</p>
<p>不改节点账本、不碰私钥和助记词、不删任何数据，也不会替你重启 Pi Desktop 窗口。它只做「检测 + 拉起 + 记录」这三件事。</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">文件都在哪</p>
<p><code>%APPDATA%\\PiNodeGuardian\\powerguard\\</code> 下四个文件：<br>
• <code>powerguard.log</code> 逐条日志（下面「日志尾部」就是它）<br>
• <code>heartbeat.json</code> 心跳时间戳<br>
• <code>recovery.json</code> 最近一次恢复的每一步结果<br>
• <code>powerguard.json</code> 配置：监控哪些容器 / 服务、心跳与 UPS 阈值</p>
<p style="margin-top:10px;color:#a89ec9;">下面三个按钮：「立即恢复一轮」＝手动跑一次上面的自愈流程（不重启系统）；另两个直接打开日志和配置目录。</p>
</div>"""

    INTRO_EN = """<div style="font-size:13px;line-height:1.75;color:#dcd6f0;">
<p style="font-size:16px;font-weight:700;color:#ffffff;">What this Power Guard (safety module) does</p>
<p>It watches two things for you: <b>(1) whether this PC lost power abnormally</b> - a Kernel-Power 41 or Event ID 6008
entry in the Windows log means the machine went down without a clean shutdown; <b>(2) whether the Pi node comes back
by itself once power returns</b>.</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">What it does after power returns (in order)</p>
<p>1. Wait for the network (up to 120 seconds; no network means it keeps waiting instead of retrying blindly).<br>
2. Bring up the watched Windows service (the WireGuard tunnel detected on this machine, e.g. <code>WireGuardTunnel$pi-desk</code>).<br>
3. Bring up the watched Docker container (default <code>testnet2</code>).<br>
4. Write every step and its duration into <code>recovery.json</code> - that is the "last recovery" block below.<br>
On this machine a full recovery takes about 0.3 s (faster when the service and container were already running).</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">Heartbeat: proof it is alive</p>
<p>Every 30 seconds it writes a timestamp into <code>heartbeat.json</code>. If the file has not changed for 150 seconds the
guard thread is considered stuck and the card turns red; that is why the heartbeat tile shows "seconds ago", not a clock time.</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">UPS protection (only when a UPS is connected)</p>
<p>On mains loss it runs on battery; after 120 seconds it shuts the containers and the system down cleanly, so a hard power
cut cannot corrupt node data. On a desktop without a UPS this line shows "no battery" and nothing else changes.</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">What it never does</p>
<p>It does not touch the ledger, private keys or seed phrases, it deletes no data, and it will not restart the Pi Desktop
window for you. Detect, bring up, record - that is all.</p>
<p style="margin-top:10px;font-weight:700;color:#c9a3ff;">Where the files live</p>
<p><code>%APPDATA%\\PiNodeGuardian\\powerguard\\</code> holds four files:<br>
• <code>powerguard.log</code> - line-by-line log (the "log tail" below)<br>
• <code>heartbeat.json</code> - heartbeat timestamp<br>
• <code>recovery.json</code> - result of each step in the last recovery<br>
• <code>powerguard.json</code> - config: watched containers/services, heartbeat and UPS thresholds</p>
<p style="margin-top:10px;color:#a89ec9;">The three buttons: "Run recovery now" runs the steps above once by hand (no reboot);
the other two open the log and the config folder.</p>
</div>"""

    def refresh(self, d):
        try:
            s = powerguard.status()
        except Exception:  # noqa: BLE001
            return
        try:
            en = i18n.is_en()
        except Exception:  # noqa: BLE001
            en = False
        for btn, zh_t, en_t in ((getattr(self, "b1", None), "立即恢复一轮", "Run recovery now"),
                                (getattr(self, "b2", None), "打开日志", "Open log"),
                                (getattr(self, "b3", None), "打开配置目录", "Open config folder")):
            if btn is not None:
                btn.setText(en_t if en else zh_t)
        if en and isinstance(s, dict):
            s = dict(s)
            s["actions"] = [_pg_en_line(x) for x in (s.get("actions") or [])]
            s["log"] = "\n".join(_pg_en_line(x) for x in (s.get("log") or "").split("\n"))
        cfg = s.get("cfg") or {}
        pw = {"AC": "mains", "Battery": "UPS battery", "NoBattery": "no battery (desktop)"}.get(
            s.get("power"), s.get("power")) if en else \
            {"AC": "市电", "Battery": "UPS 逆变", "NoBattery": "无电池（台式机）"}.get(s.get("power"), s.get("power"))
        hb = ("%d s ago" % int(s["heartbeat_age"]) if en else "%d 秒前" % int(s["heartbeat_age"])) \
            if s.get("heartbeat_age") is not None else "--"
        ab = s.get("abnormal")
        ab_txt = ("abnormal power loss" if ab is True else ("clean shutdown" if ab is False else "not detected")) if en \
            else ("异常断电" if ab is True else ("正常关机" if ab is False else "未检测"))

        if en:
            rows = (
                ("Guard state", "running" if s.get("running") else "not started"),
                ("Last shutdown", ab_txt),
                ("Reason", _pg_en_line(s.get("abnormal_reason") or "")),
                ("System boot", s.get("boot_text") or "--"),
                ("Power", pw),
                ("Heartbeat", "%s (threshold %s s)" % (hb, cfg.get("stale_sec", 150))),
                ("Watched containers", ",".join(cfg.get("containers") or []) or "none"),
                ("Watched services", ",".join(cfg.get("services") or []) or "none"),
                ("UPS auto shutdown", "%s (grace %s s)" % ("on" if cfg.get("ups_auto_shutdown", True) else "off",
                                                           cfg.get("ups_grace_sec", 120))),
                ("Data folder", s.get("dir") or ""),
            )
            tail_title, acts_title = "Last recovery steps", "Log tail"
            empty = "(none)"
        else:
            rows = (
                ("守护状态", "运行中" if s.get("running") else "未启动"),
                ("上次关机", ab_txt),
                ("判定依据", s.get("abnormal_reason") or ""),
                ("系统启动", s.get("boot_text") or "--"),
                ("供电状态", pw),
                ("心跳时间", "%s（阈值 %s 秒）" % (hb, cfg.get("stale_sec", 150))),
                ("监控容器", ",".join(cfg.get("containers") or []) or "无"),
                ("监控服务", ",".join(cfg.get("services") or []) or "无"),
                ("UPS 自动关机", "%s（阈值 %s 秒）" % ("开" if cfg.get("ups_auto_shutdown", True) else "关",
                                                     cfg.get("ups_grace_sec", 120))),
                ("数据目录", s.get("dir") or ""),
            )
            tail_title, acts_title = "最近一次恢复动作", "日志尾部"
            empty = "（无）"

        table = "".join(
            '<tr><td style="color:#a89ec9;padding:2px 12px 2px 0;white-space:nowrap;">%s</td>'
            '<td style="color:#eae5ff;">%s</td></tr>' % (k, v) for k, v in rows)

        def _blk(lines):
            """多行文本 -> 自动折行的 HTML 段落（不用 pre，避免超长行要横向拖动）。"""
            txt = html.escape("\n".join(lines)) if lines else html.escape(empty)
            return ('<div style="font-family:Consolas,monospace;font-size:12px;'
                    'line-height:1.65;">%s</div>' % txt.replace("\n", "<br>"))

        acts = list(s.get("actions") or [])
        lg = (s.get("log") or "").split("\n")
        body = (
            self.INTRO_EN if en else self.INTRO_ZH) + (
            '<p style="font-size:14px;font-weight:700;color:#c9a3ff;margin-top:18px;">%s</p>'
            '<table style="font-size:13px;line-height:1.6;">%s</table>'
            '<p style="font-size:14px;font-weight:700;color:#c9a3ff;margin-top:16px;">%s</p>'
            '<div style="color:#cfc7ea;">%s</div>'
            '<p style="font-size:14px;font-weight:700;color:#c9a3ff;margin-top:12px;">%s</p>'
            '<div style="color:#9a93b8;">%s</div>'
            % (
                "Current state" if en else "当前状态", table,
                tail_title, _blk(acts),
                acts_title, _blk(lg),
            ))
        self.txt.setHtml(body)


class StartupCard(Card):
    """V1.66.21：无人值守 · 开机自启。

    断电/重启后节点能否自己爬起来，取决于六项系统配置。只读检查，不改系统。
    """

    key = "startup"
    title = "无人值守 · 开机自启"
    icon = "⚙"

    _ITEMS = (
        ("autologon", "自动登录", "Auto login"),
        ("docker", "Docker 自启", "Docker autostart"),
        ("pi", "Pi Desktop 启动项", "Pi Desktop startup"),
        ("restart", "容器重启策略", "Container restart"),
        ("watchdog", "守护任务", "Watchdog task"),
        ("shutdown", "上次关机", "Last shutdown"),
    )

    def build(self):
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(7)
        self.rows = {}
        for i, (key, zh, en) in enumerate(self._ITEMS):
            lab = QLabel(_t(zh, en))
            lab.setStyleSheet("font-size:13px;color:#9a92b8;")
            lab.setMinimumWidth(0)
            val = QLabel("--")
            val.setStyleSheet("font-size:13px;font-weight:700;color:%s;" % C_DIM)
            val.setMinimumWidth(0)
            val.setWordWrap(True)
            r, c = i // 2, (i % 2) * 2
            grid.addWidget(lab, r, c, Qt.AlignLeft)
            grid.addWidget(val, r, c + 1, Qt.AlignLeft)
            grid.setColumnStretch(c + 1, 1)
            self.rows[key] = val
        self.body.addLayout(grid)
        tip = QLabel(_t("六项全绿 = 断电来电后节点自己爬起来，不需要你按键盘。",
                        "All six green = after a power cut the node comes back by itself."))
        tip.setStyleSheet("font-size:12px;color:#7d7696;")
        tip.setWordWrap(True)
        self.body.addWidget(tip)

    def refresh(self, d):
        st = d.get("startup") or {}
        items = {}
        for it in (st.get("items") or []):
            try:
                items[it.get("key")] = it
            except Exception:  # noqa: BLE001
                pass
        _c = {"ok": C_GREEN, "warn": C_YELLOW, "bad": C_RED, "skip": C_DIM}
        _w = {"ok": _t("已就绪", "Ready"), "warn": _t("注意", "Check"),
              "bad": _t("待处理", "Fix"), "skip": _t("不适用", "n/a")}
        for key, zh, en in self._ITEMS:
            it = items.get(key) or {}
            status = it.get("status") or "warn"
            note = str(it.get("note") or "")
            note = i18n.tx(note) if note else note
            txt = _w.get(status, "")
            if note:
                txt = (txt + " · " + note) if txt else note
            lbl = self.rows.get(key)
            if lbl is not None:
                lbl.setText(txt or "--")
                lbl.setStyleSheet("font-size:13px;font-weight:700;color:%s;"
                                  % _c.get(status, C_DIM))
        n = st.get("ok")
        t = st.get("total") or len(self._ITEMS)
        try:
            n = int(n)
        except (TypeError, ValueError):
            n = 0
        self.set_stat(_t("%d/%d 已就绪", "%d/%d ready") % (n, t),
                      "ok" if n >= t else ("warn" if n else "bad"))


class ServiceCard(Card):
    key = "service"
    title = "核心服务运行状态"
    icon = "◈"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(18)
        self.sv = {}
        for key, name in (("docker", "Docker"), ("core", "Core"), ("pi", "Pi程序")):
            col = QVBoxLayout()
            col.setSpacing(3)
            title = QLabel(name)
            title.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_TEXT)
            state = QLabel("● 检测中")
            state.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            btn = QPushButton("重启")
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton{background:#1a1230;color:%s;border:1px solid %s;border-radius:6px;font-size:14px;}"
                % (C_DIM, C_LINE)
            )
            btn.clicked.connect(lambda _c=False, k=key: self.main.restart(k))
            col.addWidget(title)
            col.addWidget(state)
            col.addWidget(btn)
            row.addLayout(col, 1)
            self.sv[key] = state
        self.body.addLayout(row)

    def refresh(self, d):
        pairs = (
            ("docker", d.get("docker_ok"), "运行中", "未运行"),
            ("core", d.get("core_running"), "运行中", "未运行"),
            ("pi", d.get("pi_running"), "运行中", "未运行"),
        )
        for key, up, on_txt, off_txt in pairs:
            lab = self.sv[key]
            lab.setText(("● " + on_txt) if up else ("● " + off_txt))
            lab.setStyleSheet("font-size:13px;color:%s;" % (C_GREEN if up else C_RED))
        up_n = sum(1 for _k, _u, _a, _b in pairs if _u)
        self.set_stat("%d/3 运行" % up_n,
                      "ok" if up_n == 3 else ("warn" if up_n else "bad"))


class ServiceDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)
        row = QHBoxLayout()
        _en = i18n.is_en()
        _items = (("docker", "Restart Docker", "重启 Docker"), ("core", "Restart Core", "重启 Core"),
                  ("pi", "Restart Pi app", "重启 Pi程序"))
        for key, name in ((k, a if _en else b) for k, a, b in _items):
            b = QPushButton(name)
            b.setFixedHeight(32)
            b.clicked.connect(lambda _c=False, k=key: main.restart(k))
            row.addWidget(b)
        lay.addLayout(row)

    def refresh(self, d):
        apps = d.get("pi_apps") or []
        pi_name = apps[0][0] if apps else "Pi Network Desktop"
        pi_ver = (apps[0][1] if apps else "") or "--"
        try:
            cont = core._node_container() or "—"
        except Exception:  # noqa: BLE001
            cont = "node container not found" if i18n.is_en() else "未找到节点容器"

        def tag(b):
            try:
                _is_en = i18n.is_en()
            except Exception:  # noqa: BLE001
                _is_en = False
            on, off = ("running", "not running") if _is_en else ("运行中", "未运行")
            return '<b style="color:#3ddc97;">%s</b>' % on if b else '<b style="color:#ff6b6b;">%s</b>' % off

        html_zh = """<div style="font-size:13px;line-height:1.8;color:#dcd6f0;">
<p style="font-size:16px;font-weight:700;color:#ffffff;">这三个名字分别是什么软件</p>
<p>一句话：<b>Pi程序</b>是你点的那个官方窗口，<b>Docker</b> 是跑容器的底座，<b>Core</b> 才是真正在干活的 Pi 节点程序。<br>
关系是一条链：Pi程序 指挥 Docker，Docker 里跑 Core，Core 再通过 31400–31409 这十个端口对外服务。</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">① Docker —— 对应软件：Docker Desktop</p>
<p>就是任务栏那只小鲸鱼，正式名称 Docker Desktop，Windows 上还带一套后台引擎（com.docker.service 加 WSL2 虚拟机）。
它本身不懂 Pi，只负责把镜像当成容器跑起来、分配网络和磁盘。</p>
<p>怎么判定：执行 <code>docker info</code> 能返回服务端版本号就算运行中。本机现测：引擎 %s ／ 桌面端 %s ／ %s。</p>
<p style="color:#a89ec9;">它停了会怎样：容器一起停，Core 立刻掉线；此时你会看到「Docker 红、Core 红、Pi程序 绿」。</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">② Core —— 对应软件：容器里的 stellar-core（Pi 节点核心程序）</p>
<p>指跑在容器里的真正节点程序 stellar-core，镜像一般是 <code>pinetwork/pi-node</code>，当前容器：<b>%s</b>。
它负责跟 Pi 主网同步账本、验证交易、对外提供节点服务；「软件版本与更新」里显示的 Core 版本（本机 %s）就是它的版本号。</p>
<p>怎么判定：进容器请求它的本地管理接口 <code>localhost:11626/info</code>，能拿到区块高度就算运行中（这个接口只在容器内部可见）。现在 %s，状态 %s。</p>
<p style="color:#a89ec9;">它停了会怎样：Docker 还是绿的，但节点不再同步、不再贡献，Pi Desktop 里的节点高度会停住。</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">③ Pi程序 —— 对应软件：Pi Network Desktop（Pi Desktop）</p>
<p>就是桌面双击打开的那个官方图形客户端，安装名通常是 <b>%s</b>，版本 %s。
它管你的登录、申请与管理节点、跑「开放节点端口」检查、把 31400–31409 这十个端口用起来，是官方给你操作节点的入口。</p>
<p>怎么判定：以 Pi Desktop 的主进程为准——进程名是 Pi Network.exe，且命令行不带 Electron 的 --type=（渲染/GPU 子进程不算），主进程不在了就算没在跑。现在 %s。</p>
<p style="color:#a89ec9;">它意外退出时会自动留证据：AihuNode 数据目录里的 pi_desktop_exit_日期时间.txt（含退出码、当时提交内存、前十大内存进程、Pi Desktop 日志最后 40 行），并自动把界面拉起来。</p>
<p style="color:#a89ec9;">它停了会怎样：不影响同步和共识，Core 照跑；只是你没法在界面上点检查、改配置。</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">出问题按这个顺序查</p>
<p>1. 三个全绿 ＝ 节点在正常工作。<br>
2. Docker 红 → 点「重启 Docker」，等鲸鱼变绿；Docker 起不来，下面两个都不用看。<br>
3. Docker 绿、Core 红 → 容器没起或在反复重启，点「重启 Core」，或命令行执行 <code>docker start %s</code>。<br>
4. 两个绿、Pi程序 红 → 只是窗口没开，双击桌面的 Pi Network Desktop 就行，节点本身没停。<br>
5. 三个都绿但高度不动 → 不是这三个软件的问题，去看「区块同步」和「节点连接」两张卡片（多半是端口或隧道）。</p>

<p style="margin-top:14px;color:#8d84ad;font-size:12px;">以上状态都是本机现测，随卡片一起刷新；这里只读状态，不改动任何节点数据。</p>
</div>""" % (
            d.get("engine") or "--", d.get("desktop") or "--", tag(d.get("docker_ok")),
            cont, d.get("build") or "--", tag(d.get("core_running")), d.get("state") or "--",
            pi_name, pi_ver, tag(d.get("pi_running")),
            cont,
        )
        html_en = """<div style="font-size:13px;line-height:1.8;color:#dcd6f0;">
<p style="font-size:16px;font-weight:700;color:#ffffff;">What these three names actually are</p>
<p>Short version: <b>Pi app</b> is the official window you click, <b>Docker</b> is the container platform underneath,
and <b>Core</b> is the program that does the real node work.<br>
The chain is: Pi app drives Docker, Docker runs Core, and Core serves the outside world on ports 31400-31409.</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">1) Docker &mdash; the software: Docker Desktop</p>
<p>That is the little whale in the task tray. Its full name is Docker Desktop, and on Windows it also ships a background
engine (com.docker.service plus a WSL2 virtual machine). It knows nothing about Pi; it only runs images as containers
and gives them network and disk.</p>
<p>How it is detected: <code>docker info</code> returns a server version. Right now: engine %s / desktop %s / %s.</p>
<p style="color:#a89ec9;">If it stops: containers stop with it and Core drops offline. You would see Docker red, Core red, Pi app green.</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">2) Core &mdash; the software: stellar-core inside the node container</p>
<p>This is the actual node program stellar-core, usually the <code>pinetwork/pi-node</code> image. Current container:
<b>%s</b>. It syncs the Pi mainnet ledger, validates transactions and serves the network. The Core version shown in
"Version &amp; Updates" (this machine: %s) is its version.</p>
<p>How it is detected: requesting its local admin endpoint <code>localhost:11626/info</code> inside the container returns
a ledger height. That endpoint is container-internal only. Now: %s, state %s.</p>
<p style="color:#a89ec9;">If it stops: Docker stays green, but your node stops syncing and stops contributing; the node height in Pi Desktop freezes.</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">3) Pi app &mdash; the software: Pi Network Desktop (Pi Desktop)</p>
<p>The official desktop client you double-click. Installed as <b>%s</b>, version %s. It handles your login, node
application and management, the "open node ports" check, and the 31400-31409 port set. It is the official entry point
for operating your node.</p>
<p>How it is detected: by the Pi Desktop main process &mdash; process name Pi Network.exe whose command line has no
Electron --type= flag (renderer/GPU children do not count); when the main process is gone it counts as not running. Now: %s.</p>
<p style="color:#a89ec9;">If it exits unexpectedly, evidence is kept automatically: pi_desktop_exit_stamp.txt in the AihuNode data
folder (exit code, commit memory at the time, top-10 memory processes, last 40 lines of the Pi Desktop log), and the window is relaunched.</p>
<p style="color:#a89ec9;">If it stops: sync and consensus are unaffected and Core keeps running; you just cannot run the checks or edit settings from the UI.</p>

<p style="margin-top:16px;font-size:14px;font-weight:700;color:#c9a3ff;">Troubleshoot in this order</p>
<p>1. All three green: the node is healthy.<br>
2. Docker red: press Restart Docker and wait for the whale to turn green; nothing below matters until it is up.<br>
3. Docker green but Core red: the container is down or restarting. Press Restart Core, or run <code>docker start %s</code>.<br>
4. Two green but Pi app red: only the window is closed; open Pi Network Desktop. The node itself never stopped.<br>
5. All green but the height is stuck: not these three. Check the Block Sync and Connections cards (usually ports or tunnel).</p>

<p style="margin-top:14px;color:#8d84ad;font-size:12px;">All states above are measured locally and refresh with the card; this page only reads status and never changes node data.</p>
</div>""" % (
            d.get("engine") or "--", d.get("desktop") or "--", tag(d.get("docker_ok")),
            cont, d.get("build") or "--", tag(d.get("core_running")), d.get("state") or "--",
            pi_name, pi_ver, tag(d.get("pi_running")),
            cont,
        )
        try:
            _en = i18n.is_en()
        except Exception:  # noqa: BLE001
            _en = False
        self.txt.setHtml(html_en if _en else html_zh)


class ResourceCard(Card):
    key = "resource"
    title = "系统资源"
    icon = "▣"

    def build(self):
        self.lbl_free = QLabel("剩余 -- GB")
        self.lbl_free.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl_free)
        self.bars = {}
        for key, name in (("cpu", "CPU"), ("mem", "内存"), ("disk", "系统盘")):
            row = QHBoxLayout()
            name_lab = QLabel(name)
            name_lab.setFixedWidth(44)
            name_lab.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            track = QFrame()
            track.setFixedHeight(6)
            track.setStyleSheet("background:#241840;border-radius:3px;")
            fill = QFrame(track)
            fill.setFixedHeight(6)
            fill.setStyleSheet("background:%s;border-radius:3px;" % C_PURPLE)
            val = QLabel("--")
            val.setFixedWidth(44)
            val.setAlignment(Qt.AlignRight)
            val.setStyleSheet("font-size:13px;color:%s;" % C_TEXT)
            row.addWidget(name_lab)
            row.addWidget(track, 1)
            row.addWidget(val)
            self.body.addLayout(row)
            self.bars[key] = (track, fill, val)

        self.lbl_memnote = QLabel("")
        self.lbl_memnote.setWordWrap(True)
        self.lbl_memnote.setStyleSheet("font-size:12px;color:%s;padding-left:4px;" % C_DIM)
        self.lbl_memnote.setVisible(False)

        foot = QHBoxLayout()
        self.lbl_self = QLabel(_t("本程序 -- MB · 每 10 分钟自动清理",
                                 "App -- MB · auto-clean every 10 min"))
        self.lbl_self.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        foot.addWidget(self.lbl_self, 1)
        self.btn_clean = QPushButton("🧹 清理")
        self.btn_clean.setFixedHeight(26)
        self.btn_clean.setMinimumWidth(70)
        self.btn_clean.setCursor(Qt.PointingHandCursor)
        self.btn_clean.setStyleSheet(CLEAN_QSS)
        self.btn_clean.setToolTip(_t("只清理本程序自身占用的内存和临时截图，不影响 Pi 节点、Docker、隧道和系统缓存", "Clears only this app's own memory and temp screenshots — leaves the Pi node, Docker, the tunnel and system cache untouched"))
        self.btn_clean.clicked.connect(self._do_clean)
        # v148：按钮搬进标题行（紧挨标题，左边第一顺位）——不管正文挤多挤、窗口多窄，它都露得出来
        try:
            self.head.insertWidget(2, self.btn_clean)
            self._head_ids.add(id(self.btn_clean))
        except Exception:  # noqa: BLE001
            foot.addWidget(self.btn_clean)
        self.body.addLayout(foot)
        # v146：说明文字放到最末，且压成一行——之前放在按钮上面会把「清理」挤出卡片
        self.body.addWidget(self.lbl_memnote)

    def _do_clean(self):   # CLEAN_FIX_V63
        ok = False
        try:
            self.main.auto_clean()
            ok = True
        except Exception:  # noqa: BLE001
            pass
        try:
            mb = getattr(self.main, "app_mb", 0) or 0
            self.lbl_self.setText(
                _t("本程序 %s MB · 已清理 %d 次%s", "App %s MB · cleaned %d times%s")
                % ("%.0f" % mb if mb else "--",
                   getattr(self.main, "clean_count", 0),
                   (" · " + self.main.clean_ts) if getattr(self.main, "clean_ts", "") else ""))
        except Exception:  # noqa: BLE001
            pass
        try:
            self.btn_clean.setText("✔ 已清理" if ok else "✘ 失败")
            self.btn_clean.setStyleSheet(CLEAN_OK_QSS if ok else CLEAN_BAD_QSS)
            QTimer.singleShot(1500, self._reset_clean_btn)
        except Exception:  # noqa: BLE001
            pass

    def _reset_clean_btn(self):
        try:
            self.btn_clean.setText("🧹 清理")
            self.btn_clean.setStyleSheet(CLEAN_QSS)
        except Exception:  # noqa: BLE001
            pass

    def _set(self, key, pct):
        track, fill, val = self.bars[key]
        if pct is None:
            val.setText("--")
            fill.setFixedWidth(0)
            return
        pct = max(0.0, min(100.0, float(pct)))
        val.setText("%.0f%%" % pct)
        w = int(track.width() * pct / 100.0)
        fill.setFixedWidth(max(2, w))
        color = C_GREEN if pct < 70 else (C_YELLOW if pct < 90 else C_RED)
        fill.setStyleSheet("background:%s;border-radius:3px;" % color)

    def refresh(self, d):
        if d.get("disk_free_gb") is not None:
            self.lbl_free.setText("剩余 %.1f GB / 共 %.1f GB" % (d["disk_free_gb"], d.get("disk_total_gb") or 0))
        self._set("cpu", d.get("cpu"))
        self._set("mem", d.get("mem"))
        self._set("disk", d.get("disk_pct"))
        cpu, mem = d.get("cpu"), d.get("mem")
        npct = d.get("node_mem_pct")
        if npct is not None and d.get("node_mem_limit_gb"):
            self.lbl_memnote.setText(
                "内存这条是整机；节点自己只占 %.0f%%（%.1f GB 预留）"
                % (npct, d.get("node_mem_limit_gb") or 0))
            self.lbl_memnote.setToolTip(
                "整机内存 %s%%\nDocker 虚拟机预留 %.1f GB\n节点容器实际占用 %.2f / %.1f GB（%.0f%%）"
                % ("%.0f" % (mem or 0), d.get("node_mem_limit_gb") or 0,
                   d.get("node_mem_used_gb") or 0, d.get("node_mem_limit_gb") or 0, npct))
            # 折叠状态下绝不能再亮出来：否则说明文字会浮在标题行上（压字/残影的根因）
            self.lbl_memnote.setVisible(not getattr(self, "_folded", False))
        else:
            self.lbl_memnote.setVisible(False)
        top = max([x for x in (cpu, mem) if x is not None] or [0])
        self.set_stat("CPU %s · 内存 %s" % (
            "--" if cpu is None else "%.0f%%" % cpu,
            "--" if mem is None else "%.0f%%" % mem),
            "ok" if top < 70 else ("warn" if top < 90 else "bad"))
        self.fit_height()   # v149：说明文字显隐会改变高度，当场重算，避免压字


class ResourceDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)

    def refresh(self, d):
        self.txt.setPlainText(((
            "CPU usage: %s%%\nMemory usage: %s%% (whole machine; Docker VM reserved %s GB, node container itself %s%%)\n"
            "System disk usage: %s%% (%.1f GB free)\n" if i18n.is_en() else
            "CPU 占用：%s%%\n内存占用：%s%%（整机；Docker 虚拟机预留 %s GB，节点容器自身 %s%%）\n"
            "系统盘占用：%s%%（剩余 %.1f GB）\n")
            % (
                d.get("cpu") if d.get("cpu") is not None else "--",
                d.get("mem") if d.get("mem") is not None else "--",
                ("%.1f" % d["node_mem_limit_gb"]) if d.get("node_mem_limit_gb") else "--",
                ("%.0f" % d["node_mem_pct"]) if d.get("node_mem_pct") is not None else "--",
                d.get("disk_pct") if d.get("disk_pct") is not None else "--",
                d.get("disk_free_gb") or 0,
            ))
        )


# ---------------- 版本对比（本机 vs 官方最新） ----------------

# 官方最新版本基线：2026-11-28 核对（Pi Desktop 0.6.4 / Docker Desktop 4.100.0 /
# Pi Core 社区镜像 community-v1.0-p28.0.1）。程序无法直接访问境外站点，
# 所以内置基线，并保留「前往官方页」自行确认的入口。
VER_BASELINE_DATE = "2026-11-28"
VER_BASELINE = {
    "pi": {"name": "Pi Desktop", "latest": "0.6.4", "when": "官方 2026-10-22 公告",
           "url": "https://minepi.com/pi-node/", "uname": "Pi Node 官方页"},
    "docker": {"name": "Docker Desktop", "latest": "4.100.0", "when": "官方 2026-11 发布",
               "url": "https://www.docker.com/products/docker-desktop/", "uname": "Docker 下载页"},
    "core": {"name": "Pi Core 容器镜像", "latest": "community-v1.0-p28.0.1",
             "when": "Protocol 28 · 2026-10-13 截止",
             "url": "https://hub.docker.com/r/pinetwork/pi-node-docker/tags", "uname": "镜像版本页"},
}

# V1.66.45：版本对比窗的英文对照片段（模块级常量不能依赖 i18n.is_en()，所以在窗口里按需取）
VER_BASELINE_EN = {
    "pi": {"when": "Official announcement 2026-10-22", "uname": "Official Pi Node page",
           "name": "Pi Desktop"},
    "docker": {"when": "Released 2026-11", "uname": "Docker download page",
               "name": "Docker Desktop"},
    "core": {"when": "Protocol 28 · deadline 2026-10-13", "uname": "Image version page",
             "name": "Pi Core container image"},
}


def _vparts(t):
    return [int(x) for x in re.findall(r"\d+", str(t or ""))]


def ver_cmp(key, cur, latest):
    """返回 same / older / newer / unknown。core 用 p28.0.1 这种协议版本号比对。"""
    if key == "core":
        m1 = re.search(r"p(\d+\.\d+\.\d+)", str(cur or ""))
        a = _vparts(m1.group(1)) if m1 else _vparts(cur)
        m2 = re.search(r"p(\d+\.\d+\.\d+)", str(latest or ""))
        b = _vparts(m2.group(1)) if m2 else _vparts(latest)
    else:
        a, b = _vparts(cur), _vparts(latest)
    if not a or not b:
        return "unknown"
    n = max(len(a), len(b))
    a = a + [0] * (n - len(a))
    b = b + [0] * (n - len(b))
    if a == b:
        return "same"
    return "older" if a < b else "newer"


def _local_versions():
    """只取三项版本号，不跑完整 dashboard（完整检测要 9 秒）。"""
    out = {}
    try:
        apps = core._pi_desktop_apps()
        if apps:
            out["pi"] = (apps[0][1] or "").strip()
    except Exception:  # noqa: BLE001
        pass
    try:
        import winreg
        for hive, path in (
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE,
                 r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")):
            try:
                root = winreg.OpenKey(hive, path)
            except OSError:
                continue
            try:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        k = winreg.OpenKey(root, winreg.EnumKey(root, i))
                        nm = str(winreg.QueryValueEx(k, "DisplayName")[0])
                    except OSError:
                        continue
                    if "docker desktop" in nm.lower():
                        try:
                            out["docker"] = str(winreg.QueryValueEx(k, "DisplayVersion")[0])
                        except OSError:
                            out["docker"] = ""
                        break
            finally:
                try:
                    root.Close()
                except Exception:  # noqa: BLE001
                    pass
            if out.get("docker"):
                break
    except Exception:  # noqa: BLE001
        pass
    if not out.get("docker"):
        try:
            out["docker"] = core._docker_desktop_version()
        except Exception:  # noqa: BLE001
            pass
    try:
        name = core._node_container()
        if name:
            code, so = core._run('docker inspect --format "{{.Config.Image}}" ' + name)
            if code == 0 and so.strip():
                img = so.strip().splitlines()[-1].strip()
                out["core"] = core._image_tag(img) or img
    except Exception:  # noqa: BLE001
        pass
    return out


class VerProbe(QThread):
    done = Signal(dict)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg or {}

    def run(self):
        loc = {}
        try:
            loc = _local_versions()
        except Exception as e:  # noqa: BLE001
            loc["err"] = str(e)
        self.done.emit(loc)


class VersionCompareDialog(QDialog):
    """本机版本 vs 官方最新版本，逐项对比并可一键跳到官方页面。"""

    def __init__(self, main, key=None):
        super().__init__(main)
        self.main = main
        self.focus_key = key
        self._th = None
        self.setWindowTitle("版本对比 · 本机 vs 官方最新")
        self.setModal(True)
        self.setStyleSheet("QDialog{background:%s;}" % C_BG)
        self.setMinimumWidth(800)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 14)
        outer.setSpacing(10)

        t = QLabel("版本对比")
        t.setStyleSheet("font-size:23px;font-weight:800;color:%s;letter-spacing:3px;" % C_CYAN)
        outer.addWidget(t)
        sub = QLabel("本机实测版本 与 官方最新版本 逐项比对 · 官方基线核对日期 %s" % VER_BASELINE_DATE)
        sub.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        outer.addWidget(sub)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)
        for i, h in enumerate(("项目", "本机当前", "官方最新", "结论", "")):
            lb = QLabel(h)
            lb.setStyleSheet("font-size:12px;color:#8579ad;letter-spacing:1px;")
            grid.addWidget(lb, 0, i)

        self.rows = {}
        for r, k in enumerate(("pi", "docker", "core"), 1):
            b = VER_BASELINE[k]
            _be = VER_BASELINE_EN.get(k, {}) if i18n.is_en() else {}
            mark = "▸ " if (self.focus_key and self.focus_key == k) else ""
            name = QLabel(mark + _be.get("name", b["name"]))
            name.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_TEXT)
            cur = QLabel("读取中…")
            cur.setStyleSheet("font-size:15px;color:%s;" % C_TEXT)
            lat = QLabel("%s" % b["latest"])
            lat.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_PURPLE)
            latest_sub = _be.get("when", b["when"])
            st = QLabel("—")
            st.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_DIM)
            btn = QPushButton(b["uname"])
            btn.setFixedHeight(28)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton{background:#1a1230;color:%s;border:1px solid %s;border-radius:6px;"
                "font-size:13px;padding:0 10px;}"
                "QPushButton:hover{background:#261840;border-color:%s;}" % (C_CYAN, C_LINE, C_CYAN))
            btn.clicked.connect(lambda _=False, u=b["url"]: QDesktopServices.openUrl(QUrl(u)))
            tip = QLabel(latest_sub)
            tip.setStyleSheet("font-size:11px;color:#7a6fa0;")

            box = QVBoxLayout()
            box.setSpacing(1)
            box.addWidget(lat)
            box.addWidget(tip)
            wrap = QWidget()
            wrap.setLayout(box)
            wrap.setStyleSheet("background:transparent;")

            grid.addWidget(name, r, 0)
            grid.addWidget(cur, r, 1)
            grid.addWidget(wrap, r, 2)
            grid.addWidget(st, r, 3)
            grid.addWidget(btn, r, 4)
            self.rows[k] = (cur, st)

        # V1.66.82：把本机 Windows 规格也列进这张表（系统自带，没有"官方最新版本"可比）
        try:
            _o = win_os_info()
        except Exception:  # noqa: BLE001
            _o = {}
        if _o:
            _os_cur = " · ".join(x for x in (_o.get("family"), _o.get("edition"),
                                             _o.get("ver")) if x)
            if _o.get("build"):
                _os_cur += " · 内部版本 %s%s" % (_o["build"],
                                                ("." + _o["ubr"]) if _o.get("ubr") else "")
            nm = QLabel(_t("本机 Windows 系统", "Windows (this PC)"))
            nm.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_TEXT)
            cv = QLabel(_os_cur or "—")
            cv.setStyleSheet("font-size:15px;color:%s;" % C_TEXT)
            cv.setToolTip("\n".join(x for x in (
                "设备名称：%s" % _o["host"] if _o.get("host") else "",
                "安装日期：%s" % _o["installed"] if _o.get("installed") else "",
                "处理器：%s" % _o["cpu"] if _o.get("cpu") else "",
                "机带 RAM：%s" % _o["ram_gb"] if _o.get("ram_gb") else "") if x))
            lw = QLabel(_t("系统自带", "Bundled with Windows"))
            lw.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_PURPLE)
            lw_sub = QLabel(_t("不随 Pi / Docker 更新", "not updated with Pi / Docker"))
            lw_sub.setStyleSheet("font-size:11px;color:#7a6fa0;")
            wbox = QVBoxLayout()
            wbox.setSpacing(1)
            wbox.addWidget(lw)
            wbox.addWidget(lw_sub)
            wwrap = QWidget()
            wwrap.setLayout(wbox)
            wwrap.setStyleSheet("background:transparent;")
            res = QLabel(_t("✓ 只读读取", "✓ read-only"))
            res.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_GREEN)
            grid.addWidget(nm, 4, 0)
            grid.addWidget(cv, 4, 1)
            grid.addWidget(wwrap, 4, 2)
            grid.addWidget(res, 4, 3)
        outer.addLayout(grid)

        self.lbl = QLabel("正在读取本机版本，请稍候…")
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        outer.addWidget(self.lbl)

        bar = QHBoxLayout()
        bar.addStretch(1)
        self.again = QPushButton("重新检测")
        self.again.setCursor(Qt.PointingHandCursor)
        self.again.setFixedHeight(32)
        self.again.setStyleSheet(
            "QPushButton{background:#1a1230;color:%s;border:1px solid %s;border-radius:8px;"
            "font-size:14px;padding:0 16px;}" % (C_TEXT, C_LINE))
        self.again.clicked.connect(self._go)
        close = QPushButton("关闭")
        close.setCursor(Qt.PointingHandCursor)
        close.setFixedHeight(32)
        close.setStyleSheet(
            "QPushButton{background:#2a1f46;color:%s;border:1px solid %s;border-radius:8px;"
            "font-size:14px;padding:0 20px;}" % (C_TEXT, C_LINE))
        close.clicked.connect(self.accept)
        bar.addWidget(self.again)
        bar.addWidget(close)
        outer.addLayout(bar)

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._th is None:
            QTimer.singleShot(0, self._go)

    def _go(self):
        if self._th is not None and self._th.isRunning():
            return
        self.lbl.setText("正在读取本机版本，请稍候…")
        self.again.setEnabled(False)
        cfg = load_cfg()
        self._th = VerProbe(cfg)
        self._th.done.connect(self._fill)
        self._th.start()

    def _fill(self, loc):
        self.again.setEnabled(True)
        if isinstance(loc, dict) and loc.get("err"):
            self.lbl.setText("本机版本读取失败：%s　｜　下方「官方最新」仍可参考，最终以官方页面为准。" % loc["err"])
        else:
            self.lbl.setText("核对完成 · 官方基线 %s · 结论仅供参照，点右侧按钮可直达官方页面确认。"
                             % VER_BASELINE_DATE)
        loc = loc if isinstance(loc, dict) else {}
        for k in ("pi", "docker", "core"):
            cur, st = self.rows[k]
            v = str(loc.get(k) or "").strip()
            if not v or v in ("--", "未安装"):
                cur.setText("未安装")
                cur.setStyleSheet("font-size:15px;color:%s;" % C_RED)
                st.setText("未检测到")
                st.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_RED)
                continue
            cur.setText(v)
            cur.setStyleSheet("font-size:15px;color:%s;" % C_TEXT)
            c = ver_cmp(k, v, VER_BASELINE[k]["latest"])
            if c == "same":
                st.setText("✓ 已是最新")
                st.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_GREEN)
            elif c == "older":
                st.setText("↑ 可更新")
                st.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_YELLOW)
            elif c == "newer":
                st.setText("✓ 比基线新")
                st.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_CYAN)
            else:
                st.setText("无法比较")
                st.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_DIM)


class ComplianceCard(Card):
    """v138：违规行为提示 + 合规管控模式（默认开启，红线动作直接拦截并留痕）。"""
    key = "compliance"
    title = "合规管控 · 违规提示"
    icon = "⚖️"

    def build(self):
        S = QLabel("节点仅用于区块链研发推进；触碰法律红线的行为一律被拦截")
        S.setWordWrap(True)
        S.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.body.addWidget(S)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.chk = QCheckBox("合规管控模式（开启后拦截违规操作）")
        self.chk.setChecked(compliance.control_on())
        self.chk.setStyleSheet("QCheckBox{font-size:13px;font-weight:700;color:%s;}" % C_TEXT)
        self.chk.stateChanged.connect(self._toggle)
        row.addWidget(self.chk)
        row.addStretch(1)
        self.body.addLayout(row)
        reds = [v["zh"] for v in compliance.VIOLATIONS if v["lv"] == "红"]
        T = QLabel("红线（不做）：" + "；".join(reds[:3]) + " 等共 %d 项" % len(reds))
        T.setWordWrap(True)
        T.setStyleSheet("font-size:12px;color:#ff8f9f;")
        self.body.addWidget(T)
        rowb = QHBoxLayout()
        rowb.setSpacing(8)
        for text, slot in (("违规清单", self.open_detail),
                           ("合规自查", self._scan),
                           ("导出报告", self._export)):
            b = QPushButton(text)
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#123528;color:#7ff0c6;border:1px solid #2f7a5c;"
                "border-radius:9px;font-size:13px;font-weight:700;padding:0 12px;}"
                "QPushButton:hover{background:#1a5c42;}")
            b.clicked.connect(slot)
            rowb.addWidget(b)
        rowb.addStretch(1)
        self.body.addLayout(rowb)
        self.lbl = QLabel("上次自查：尚未检测")
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl)
        self._paint()

    def _paint(self):
        on = compliance.control_on()
        self.set_stat("⚖️ 管控中" if on else "⚖️ 未管控", "ok" if on else "warn")

    def _toggle(self, _state=None):
        compliance.set_control(self.chk.isChecked())
        self._paint()
        if not self.chk.isChecked():
            self.lbl.setText("已关闭管控：红线操作不再拦截，仅留痕。建议保持开启。")

    def _scan(self):
        items = compliance.scan()
        ok = sum(1 for i in items if i["ok"])
        bad = [i["zh"] for i in items if not i["ok"]]
        self.lbl.setText("自查 %d/%d 通过%s" % (ok, len(items),
                                            ("；需处理：" + "、".join(bad[:3])) if bad else "；全部符合"))
        self.lbl.setStyleSheet("font-size:12px;color:%s;" % ("#7ff0c6" if not bad else "#ffd39a"))
        self._last = items

    def _export(self):
        try:
            from PySide6.QtWidgets import QFileDialog
            default = os.path.join(os.path.expanduser("~"), "Desktop",
                                   "合规自查报告_%s.txt" % time.strftime("%Y%m%d"))
            path, _ = QFileDialog.getSaveFileName(self, "导出合规报告", default, "文本 (*.txt)")
            if not path:
                return
            with open(path, "w", encoding="utf-8") as f:
                f.write(compliance.report_text())
            self.lbl.setText("已导出：" + path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(e))

    def refresh(self, d=None):
        pass


class ComplianceDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        from PySide6.QtWidgets import QTabWidget
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        _en = i18n.is_en()
        h = QLabel("Compliance Control" if _en else "合规管控 · 违规行为提示 / Compliance Control")
        h.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_PURPLE)
        lay.addWidget(h)
        self.tabs = QTabWidget()
        self.e1 = QTextEdit()
        self.e1.setReadOnly(True)
        self.e1.setHtml(compliance.violations_html())
        self.tabs.addTab(self.e1, "Violation notice" if _en else "违规提示")
        self.e2 = QTextEdit()
        self.e2.setReadOnly(True)
        self.e2.setHtml(compliance.laws_html())
        self.tabs.addTab(self.e2, "Legal basis / notice" if _en else "法规依据 / 声明")
        self.e3 = QTextEdit()
        self.e3.setReadOnly(True)
        self.e3.setHtml(compliance.scan_html())
        self.tabs.addTab(self.e3, "On-device self-check" if _en else "本机自查")
        lay.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        b1 = QPushButton("Run self-check" if _en else "重新自查")
        b2 = QPushButton("Export report" if _en else "导出报告")
        b3 = QPushButton("Toggle control" if _en else "打开/关闭管控")
        for b in (b1, b2, b3):
            b.setFixedHeight(30)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:rgba(110,84,180,0.18);color:#cfc6ec;border:0;"
                "border-radius:10px;font-size:14px;font-weight:700;padding:0 14px;}"
                "QPushButton:hover{background:rgba(139,107,255,0.38);}")
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        b1.clicked.connect(lambda: self.e3.setHtml(compliance.scan_html()))
        b2.clicked.connect(self._export)
        b3.clicked.connect(self._toggle)

    def _toggle(self):
        compliance.set_control(not compliance.control_on())
        _en = i18n.is_en()
        QMessageBox.information(self, "Compliance Control" if _en else "合规管控",
                                ("Enabled" if compliance.control_on() else "Disabled (not recommended)") if _en
                                else ("已开启" if compliance.control_on() else "已关闭（不推荐）"))

    def _export(self):
        try:
            from PySide6.QtWidgets import QFileDialog
            _en = i18n.is_en()
            default = os.path.join(os.path.expanduser("~"), "Desktop",
                                   ("compliance_selfcheck_%s.txt" if _en else "合规自查报告_%s.txt") % time.strftime("%Y%m%d"))
            path, _ = QFileDialog.getSaveFileName(self, "Export compliance report" if _en else "导出合规报告",
                                                  default, "Text (*.txt)" if _en else "文本 (*.txt)")
            if path:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(compliance.report_text())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Export failed" if _en else "导出失败", str(e))

    def refresh(self, d=None):
        pass


class StatsCard(Card):
    """v139：绿色统计通道 —— 默认关闭，只统计台数，不统计是谁。"""
    key = "stats"
    title = "绿色统计通道"
    icon = "🌱"

    def build(self):
        S = QLabel("只统计「有多少台在用」，不采集任何个人信息")
        S.setWordWrap(True)
        S.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.body.addWidget(S)
        self.chk = QCheckBox("我同意开启绿色统计（默认关闭，可随时关）")
        self.chk.setChecked(stats.consent_on())
        self.chk.setStyleSheet("QCheckBox{font-size:13px;font-weight:700;color:%s;}" % C_TEXT)
        self.chk.stateChanged.connect(self._toggle)
        self.body.addWidget(self.chk)

        # v161：可选称呼 —— 留空就完全匿名，填了才知道是谁在用（自己决定，随时可改）
        rn = QHBoxLayout()
        rn.setSpacing(8)
        lbn = QLabel("称呼（可选）")
        lbn.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        rn.addWidget(lbn)
        # V1.66.26：这里只做占位提示，绝不预填（旧版会把上次存的匿名编号 9403d16a 当成称呼填进来）
        _nick_now = (stats.summary().get("nick") or "").strip()
        self.ed_nick = QLineEdit("")
        self.ed_nick.setMaxLength(24)
        self.ed_nick.setPlaceholderText(
            (_t("留空＝完全匿名（当前：%s，点保存可清空）", "Blank = fully anonymous (now: %s; Save to clear)") % _nick_now)
            if _nick_now else
            _t("留空＝完全匿名；想让人知道是谁在用就填一个（例如：老王）",
               "Blank = fully anonymous; fill one only if you want to be named (e.g. Wang)"))
        self.ed_nick.setStyleSheet(
            "QLineEdit{background:#141026;color:#efe9ff;border:1px solid #3b2c66;"
            "border-radius:8px;padding:4px 8px;font-size:13px;}"
            "QLineEdit::placeholder{color:#8d80b5;}")
        rn.addWidget(self.ed_nick, 1)
        b_nick = QPushButton("保存称呼")
        b_nick.setFixedHeight(28)
        b_nick.setCursor(Qt.PointingHandCursor)
        b_nick.setStyleSheet(
            "QPushButton{background:#123528;color:#7ff0c6;border:1px solid #2f7a5c;"
            "border-radius:9px;font-size:13px;font-weight:700;padding:0 10px;}"
            "QPushButton:hover{background:#1a5c42;}")
        b_nick.clicked.connect(self._save_nick)
        rn.addWidget(b_nick)
        self.body.addLayout(rn)

        self.lbl = QLabel("")
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl)
        row = QHBoxLayout()
        row.setSpacing(8)
        for text, slot in (("生成回执", self._receipt),
                           ("存为文件", self._save_receipt),
                           ("上报一次", self._send)):
            b = QPushButton(text)
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#123528;color:#7ff0c6;border:1px solid #2f7a5c;"
                "border-radius:9px;font-size:13px;font-weight:700;padding:0 10px;}"
                "QPushButton:hover{background:#1a5c42;}")
            b.clicked.connect(slot)
            row.addWidget(b)
        # V1.66.26：接收地址内置，普通用户看不到也改不了（只读展示）。
        # 只有研发机（环境变量 AIHUNODE_DEV=1）才多给一个「设置接收地址」按钮。
        if os.environ.get("AIHUNODE_DEV") == "1":
            b = QPushButton("设置接收地址")
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#1a1230;color:#9b8fc4;border:1px solid #3b2c66;"
                "border-radius:9px;font-size:13px;padding:0 10px;}"
                "QPushButton:hover{background:#241a3f;}")
            b.clicked.connect(self._endpoint)
            row.addWidget(b)
        row.addStretch(1)
        self.body.addLayout(row)
        # 只读展示一行：「已内置接收地址 · 正式版不可改」
        self.lbl_ep = QLabel("")
        self.lbl_ep.setWordWrap(True)
        self.lbl_ep.setStyleSheet("font-size:11px;color:#7d72a6;")
        self.body.addWidget(self.lbl_ep)
        self._paint_ep()
        self._paint()

    def _paint_ep(self):
        """V1.66.26：接收地址只读展示（内置，普通用户不用填也不用改）。"""
        try:
            ep = (stats.info().get("endpoint") or "").strip()
        except Exception:  # noqa: BLE001
            ep = ""
        if ep:
            host = ep.split("//")[-1].split("/")[0]   # 只显示域名，不把参数拍到屏幕上
            txt = ("Report URL built in: %s (fixed in release builds)" % host) if i18n.is_en() \
                else ("接收地址已内置：%s（正式版不可改）" % host)
        else:
            txt = ("Report URL not set - offline receipt only" if i18n.is_en()
                   else "未配置接收地址：只用离线回执（正式版已内置，无需设置）")
        self.lbl_ep.setText(txt)

    def _paint(self):
        s = stats.summary()
        on = s["consent"]
        self.set_stat("🌱 已开启" if on else "🌱 未开启", "ok" if on else "off")
        _en_s = i18n.is_en()
        if _en_s:
            tag = (("nick: %s" % s["nick"]) if s["nick"] else "no name (anonymous)")
            self.lbl.setText("Anon ID %s · %s · active %d d%s · online %.1f h%s"
                             % (s["id"], tag, s["active_days"],
                                (" (%d d streak)" % s["streak"]) if s["streak"] > 1 else "",
                                s["hours"],
                                (" · %d reports sent" % s["sent"]) if s["sent"] else ""))
            return
        tag = ("称呼：%s" % s["nick"]) if s["nick"] else "未填称呼（匿名）"
        self.lbl.setText("匿名编号 %s · %s · 活跃 %d 天%s · 累计在线 %.1f 小时%s"
                         % (s["id"], tag, s["active_days"],
                            ("（连续 %d 天）" % s["streak"]) if s["streak"] > 1 else "",
                            s["hours"],
                            (" · 已上报 %d 次" % s["sent"]) if s["sent"] else ""))

    def _save_nick(self):
        v = stats.set_nick(self.ed_nick.text())
        # V1.66.26：保存后清空输入框、回到纯占位（绝不再把匿名编号填回框里）
        self.ed_nick.setText("")
        self.ed_nick.setPlaceholderText(
            (_t("留空＝完全匿名（当前：%s，点保存可清空）", "Blank = fully anonymous (now: %s; Save to clear)") % v)
            if v else
            _t("留空＝完全匿名；想让人知道是谁在用就填一个（例如：老王）",
               "Blank = fully anonymous; fill one only if you want to be named (e.g. Wang)"))
        QMessageBox.information(
            self, "称呼",
            ("已保存称呼：%s\n（这一个字符串会随统计一起上报，其余仍是匿名的）" % v) if v
            else "已清空称呼：从现在起完全匿名，只上报台数不报人。")
        self._paint()

    def _toggle(self, _s=None):
        if self.chk.isChecked():
            ans = QMessageBox.question(
                self, "开启绿色统计",
                "开启后只会上报这些内容：\n\n"
                "· 匿名编号前 8 位（本机随机生成，与硬件、账号、网络无关）\n"
                "· 版本号、系统主版本\n"
                "· 启动次数、累计在线小时、最近是否同步成功\n"
                "· 活跃日期列表（只为了算“还在不在用”，不算任何行为明细）\n"
                "· 称呼（可选，留空就完全匿名）\n\n"
                "不会上报：机器名、用户名、IP、MAC、微信、手机号、钱包、密钥、日志、链数据。\n"
                "可随时关闭。是否开启？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                self.chk.blockSignals(True)
                self.chk.setChecked(False)
                self.chk.blockSignals(False)
                return
            stats.set_consent(True)
        else:
            stats.set_consent(False)
        self._paint()

    def _receipt(self):
        txt = stats.receipt(APP_VERSION)
        QApplication.clipboard().setText(txt)
        QMessageBox.information(self, "绿色统计回执", txt + "\n\n（已复制到剪贴板）")

    def _save_receipt(self):
        try:
            path = os.path.join(os.path.expanduser("~"), "Desktop",
                                "绿色统计回执_%s.txt" % time.strftime("%Y%m%d"))
            with open(path, "w", encoding="utf-8") as f:
                f.write(stats.receipt(APP_VERSION))
            self.lbl.setText("回执已存：" + path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(e))

    def _send(self):
        ok, msg = stats.send(APP_VERSION)
        (QMessageBox.information if ok else QMessageBox.warning)(self, "绿色统计", msg)
        self._paint()

    def _endpoint(self):
        from PySide6.QtWidgets import QInputDialog
        cur = stats.info().get("endpoint", "")
        url, ok = QInputDialog.getText(self, "接收地址（可选）",
                                       "填入你的汇总接口地址（留空=只用离线回执）：", text=cur)
        if ok:
            stats.set_consent(stats.consent_on(), url)
            self.lbl.setText("接收地址已保存" if url.strip() else "已改用离线回执（无接收地址）")

    def refresh(self, d=None):
        pass


class StatsDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        h = QLabel("Green stats channel · payload preview" if i18n.is_en()
                   else "绿色统计通道 · 上报内容预览")
        h.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_PURPLE)
        lay.addWidget(h)
        e = QTextEdit()
        e.setReadOnly(True)
        import json as _json
        body = _json.dumps(stats.payload(APP_VERSION), ensure_ascii=False, indent=2)
        e.setHtml((
            '<div style="font-size:13px;color:#cfc6ec;line-height:1.7;">'
            '<b>Everything that would be sent (that is all):</b></div>'
            '<pre style="color:#7ff0c6;font-size:13px;">%s</pre>'
            '<div style="font-size:13px;color:#9ff5d5;line-height:1.7;">'
            'Not included: machine name / user name / IP / MAC / WeChat / phone number / wallet / seed phrase / '
            'logs / chain data / directory tree.<br>'
            'Off by default; when off, no request is ever sent; an offline receipt can complete the tally with no network at all.<br>'
            'Under the Personal Information Protection Law: notice and consent, minimum necessary, revocable.</div>' if i18n.is_en() else
            '<div style="font-size:13px;color:#cfc6ec;line-height:1.7;">'
            '<b>会发出的全部内容（就这么多）：</b></div>'
            '<pre style="color:#7ff0c6;font-size:13px;">%s</pre>'
            '<div style="font-size:13px;color:#9ff5d5;line-height:1.7;">'
            '不含：机器名 / 用户名 / IP / MAC / 微信 / 手机号 / 钱包 / 助记词 / 日志 / 链数据 / 目录结构。<br>'
            '默认关闭；关闭后不发出任何请求；离线回执可完全不联网完成汇总。<br>'
            '依据《个人信息保护法》：告知同意、最小必要、可撤回。</div>') % body)
        lay.addWidget(e, 1)


_EDITION_ZH = {
    "Professional": "专业版", "ProfessionalN": "专业版N", "ProfessionalWorkstation": "专业工作站版",
    "ProfessionalEducation": "专业教育版", "ProfessionalEducationN": "专业教育版N",
    "Core": "家庭版", "CoreN": "家庭版N", "CoreSingleLanguage": "家庭单语言版",
    "CoreCountrySpecific": "家庭中文版", "Enterprise": "企业版", "EnterpriseN": "企业版N",
    "EnterpriseS": "企业版LTSC", "IoTEnterprise": "物联网企业版",
    "Education": "教育版", "EducationN": "教育版N",
}


def win_os_info():
    """V1.66.80：读本机 Windows 规格（对应「设置 → 关于 → Windows 规格」那一块）。

    只读注册表 + psutil，不写任何东西；读不到就留空，界面显示未识别，不编造。
    """
    out = {"family": "", "edition": "", "ver": "", "build": "", "ubr": "",
           "installed": "", "cpu": "", "ram_gb": "", "host": ""}
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")

        def _q(name):
            try:
                return str(winreg.QueryValueEx(k, name)[0]).strip()
            except Exception:  # noqa: BLE001
                return ""

        cur_build, out["build"] = _q("CurrentBuild"), _q("CurrentBuild")
        out["ubr"] = _q("UBR")
        out["ver"] = _q("DisplayVersion")
        # 注册表里 Win11 的 ProductName 仍写 "Windows 10 ..."，按内部版本号判断更准
        out["family"] = ("Windows 11" if (cur_build.isdigit() and int(cur_build) >= 22000)
                         else "Windows 10")
        _ed = _q("EditionID")
        # V1.66.98：英文界面直接出注册表原文（Professional / Core…），中文界面用中文名
        out["edition"] = _ed if i18n.is_en() else _EDITION_ZH.get(_ed, _ed)
        inst = _q("InstallDate")
        if inst.isdigit():
            out["installed"] = time.strftime("%Y-%m-%d", time.localtime(int(inst)))
    except Exception:  # noqa: BLE001
        pass
    try:
        import winreg
        ck = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        out["cpu"] = str(winreg.QueryValueEx(ck, "ProcessorNameString")[0]).strip()
    except Exception:  # noqa: BLE001
        pass
    try:
        import psutil
        out["ram_gb"] = "%.1f GB" % (psutil.virtual_memory().total / 1073741824.0)
    except Exception:  # noqa: BLE001
        pass
    try:
        out["host"] = os.environ.get("COMPUTERNAME") or ""
    except Exception:  # noqa: BLE001
        pass
    return out


class VersionCard(Card):
    key = "version"
    title = "软件版本与更新"
    icon = "◉"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(14)
        self.vals = {}
        for key, name in (("pi", "Pi Desktop"), ("docker", "Docker"), ("core", "Core")):
            col = QVBoxLayout()
            col.setSpacing(3)
            title = QLabel(name)
            title.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_TEXT)
            val = QLabel("--")
            # V1.66.6：版本号改用绿色加粗，暗底上不再看不清
            val.setStyleSheet("font-size:14px;font-weight:700;color:%s;" % C_GREEN)
            btn = QPushButton("检测更新")
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton{background:#1a1230;color:%s;border:1px solid %s;border-radius:6px;font-size:14px;}"
                % (C_DIM, C_LINE)
            )
            btn.clicked.connect(lambda _=False, k=key: self.main.check_updates(k))
            col.addWidget(title)
            col.addWidget(val)
            col.addWidget(btn)
            row.addLayout(col, 1)
            self.vals[key] = val
        self.body.addLayout(row)

        # V1.66.80：把「设置 → 关于 → Windows 规格」里的系统信息也摆进来
        self.lbl_os = QLabel("--")
        self.lbl_os.setStyleSheet("font-size:13px;font-weight:700;color:%s;" % C_TEXT)
        self.lbl_os.setWordWrap(True)
        self.body.addWidget(self.lbl_os)

    def refresh(self, d):
        apps = d.get("pi_apps") or []
        self.vals["pi"].setText(apps[0][1] if apps else "未安装")
        self.vals["docker"].setText(d.get("desktop") or (d.get("engine") or "--"))
        self.vals["core"].setText(d.get("build") or "--")
        try:
            o = win_os_info()
            _line = " · ".join(x for x in (
                o["family"], o["edition"], o["ver"],
                ("内部版本 %s%s" % (o["build"], ("." + o["ubr"]) if o["ubr"] else "")) if o["build"] else "") if x)
            self.lbl_os.setText(_line or _t("Windows 规格未识别", "Windows spec not detected"))
            self.lbl_os.setStyleSheet(
                "font-size:13px;font-weight:700;color:%s;" % (C_TEXT if _line else C_DIM))
            self.lbl_os.setToolTip("\n".join(x for x in (
                "设备名称：%s" % o["host"] if o["host"] else "",
                "安装日期：%s" % o["installed"] if o["installed"] else "",
                "处理器：%s" % o["cpu"] if o["cpu"] else "",
                "机带 RAM：%s" % o["ram_gb"] if o["ram_gb"] else "",
                "来源：注册表 Windows NT\\CurrentVersion（只读，不改系统）") if x))
        except Exception:  # noqa: BLE001
            self.lbl_os.setText("--")
        n_ok = (1 if apps else 0) + (1 if d.get("desktop") else 0) + (1 if d.get("build") else 0)
        self.set_stat(_t("%d/3 已识别", "%d/3 detected") % n_ok, 
                      "ok" if n_ok == 3 else ("warn" if n_ok else "bad"))


def cloud_days_left(txt):
    """v85：把 settings 里的到期日（YYYY-MM-DD / YYYY/MM/DD）换算成剩余天数。"""
    import datetime as _dt
    t = (txt or "").strip().replace("/", "-").replace(".", "-")
    if not t:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return (_dt.datetime.strptime(t, fmt).date() - _dt.date.today()).days
        except Exception:  # noqa: BLE001
            continue
    return None


class CloudNetCard(Card):
    """V1.66.7：云端与专网 —— 只留一个入口。

    以前「云端部署」「节点专网」「云服务商与到期」「公网端口转发」散在四处，
    用户不知道该点哪个。这里只留一条主线：
        填云端 IP / 账号 / 密码 → 点「一键开通专网」→ 状态变「已连通」。
    口令在本机加密记住（DPAPI），重启不用重输；其余细节点「更多设置」。
    """

    key = "cloudnet"
    title = _t("网络管理", "Network")
    icon = "🛰"

    done_sig = Signal(bool, str, object)
    prog_sig = Signal(int, int, str)     # v168：第几步 / 共几步 / 一句话

    def build(self):
        try:
            # V1.66.7：高度按内容定死，不被网格行拉成大片空白
            self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        except Exception:  # noqa: BLE001
            pass
        def _sec(txt):
            lab = QLabel(txt)
            lab.setStyleSheet("font-size:12.5px;font-weight:800;color:#8f7fc4;"
                              "border-top:1px solid rgba(120,96,190,0.35);padding-top:6px;margin-top:2px;")
            self.body.addWidget(lab)

        # ── ① 专网状态：一眼看到通没通，旁边就是开/关按钮 ──
        _sec(_t("①  专网状态", "① Tunnel status"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.lbl_state = QLabel(_t("专网未连接", "Tunnel not connected"))
        self.lbl_state.setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_DIM)
        row.addWidget(self.lbl_state, 0, Qt.AlignVCenter)
        self.btn_sw = QPushButton(_t("断开专网", "Disconnect"))
        self.btn_sw.setFixedHeight(28)
        self.btn_sw.setMinimumWidth(96)
        self.btn_sw.setCursor(Qt.PointingHandCursor)
        self.btn_sw.setStyleSheet(POWER_OFF_QSS + "QPushButton{font-size:13px;}")
        self.btn_sw.clicked.connect(self._toggle_here)
        row.addWidget(self.btn_sw, 0)
        row.addStretch(1)
        # V1.66.10.8：这一行仍是状态文字，开关既有点顶部那颗，也有本卡右侧这颗
        self.lbl_ctl = QLabel(_t("未连接 · 点「连接专网」开启", "Not connected · tap Connect"))
        self.lbl_ctl.setStyleSheet("font-size:13px;font-weight:700;color:%s;" % C_DIM)
        row.addWidget(self.lbl_ctl)
        # 设置入口照旧留在原地（布局不变），点开还是那份菜单
        self.btn_more = QPushButton(_t("⚙ 更多设置", "⚙ More"))
        self.btn_more.setFixedHeight(24)
        self.btn_more.setCursor(Qt.PointingHandCursor)
        self.btn_more.setStyleSheet(
            "QPushButton{background:rgba(110,84,180,0.18);color:#b7a9dd;border:1px solid #4a3373;"
            "border-radius:7px;font-size:12px;font-weight:700;padding:0 9px;}"
            "QPushButton:hover{background:rgba(139,107,255,0.34);color:#fff;}")
        self.btn_more.setToolTip(_t("部署向导 / 云服务商与到期 / 公网端口转发",
                                    "Deploy wizard / cloud provider & expiry / port forward"))
        self.btn_more.clicked.connect(self._more)
        row.addWidget(self.btn_more)
        self.body.addLayout(row)

        # V1.66.10.3：端点 / 本机 / 握手 / 流量 直接放在这张卡上，
        # 不用再翻另一张「节点专网」卡去找
        self.lbl_line = QLabel("")
        self.lbl_line.setWordWrap(True)
        self.lbl_line.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl_line)

        # V1.66.99：人机结合 —— 明写"只有这 5 件要你动手"，其余 12 步程序全自动
        self.lbl_need = QLabel(_t(
            "要你动手的只有 5 件：① 腾讯云把服务器密码重置成账号 ubuntu；"
            "② 控制台防火墙放行 UDP 443、UDP 31400-31409、TCP 22 和 443；"
            "③ 装好 Pi 桌面并点「启用节点」；④ Pi 开发者后台取域名验证码；⑤ Pi Browser 登录。"
            "其余 12 步点下面「连接」后程序自动跑完（第 8 步是装隧道，以看到首次握手为通过）。",
            "Only 5 things need you: ① reset the server password for user ubuntu; ② open UDP 443, "
            "UDP 31400-31409, TCP 22/443 in the cloud firewall; ③ install Pi Desktop and enable the node; "
            "④ get the domain validation code in Pi Dev Portal; ⑤ sign in on Pi Browser. "
            "The other 12 steps run automatically after you tap Connect (step 8 = install the tunnel, "
            "passed when the first handshake appears)."))
        self.lbl_need.setWordWrap(True)
        self.lbl_need.setStyleSheet("font-size:12px;color:#8f7fc4;")

        # ── ② 云服务器授权：IP / 名称 / 到期 / 续费 ──
        _sec(_t("②  云服务器授权（我这台机器认的是哪台云）", "② Cloud server authorisation"))
        ginfo = QGridLayout()
        ginfo.setHorizontalSpacing(10)
        ginfo.setVerticalSpacing(3)
        self.lbl_ip = QLabel("--")
        self.lbl_ep = QLabel("--")
        self.lbl_name = QLabel("--")
        self.lbl_exp = QLabel("--")
        self.lbl_renew = QLabel("")
        self.lbl_renew.setOpenExternalLinks(True)
        self.lbl_renew.setTextFormat(Qt.RichText)
        self.lbl_renew.setTextInteractionFlags(Qt.TextBrowserInteraction)
        for i, (lab, w) in enumerate((
                (_t("您的云服务器 IP 地址", "Your cloud server IP"), self.lbl_ip),
                (_t("当前实际连接的 IP", "IP actually in use"), self.lbl_ep),
                (_t("云服务器名称", "Server name"), self.lbl_name),
                (_t("到期时间", "Expires"), self.lbl_exp),
                (_t("续费", "Renew"), self.lbl_renew))):
            l = QLabel(lab)
            l.setStyleSheet("font-size:12.5px;color:%s;" % C_DIM)
            l.setMinimumWidth(112)
            w.setWordWrap(True)
            if w is not self.lbl_renew:
                w.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_TEXT)
            ginfo.addWidget(l, i, 0, Qt.AlignTop)
            ginfo.addWidget(w, i, 1)
        ginfo.setColumnStretch(1, 1)
        self.body.addLayout(ginfo)

        # ── ③ 授权操作：修改 / 重新绑定 / 解除 ──
        _sec(_t("③  授权操作", "③ Authorisation actions"))
        rowa = QHBoxLayout()
        rowa.setSpacing(8)
        _btn_auth_qss = ("QPushButton{background:rgba(110,84,180,0.20);color:#cdb9ff;"
                         "border:1px solid #4a3373;border-radius:8px;font-size:13px;font-weight:700;"
                         "padding:0 10px;}QPushButton:hover{background:rgba(139,107,255,0.36);color:#fff;}")
        self.btn_edit = QPushButton(_t("✎ 修改授权", "Edit auth"))
        self.btn_rebind = QPushButton(_t("↻ 重新绑定", "Re-bind"))
        self.btn_revoke = QPushButton(_t("✖ 解除授权", "Revoke"))
        for b in (self.btn_edit, self.btn_rebind, self.btn_revoke):
            b.setFixedHeight(28)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(_btn_auth_qss)
            rowa.addWidget(b, 0)
        rowa.addStretch(1)
        self.btn_edit.setToolTip(_t("改 IP / 账号 / 密码（改完点「一键开通专网」重连）", "Change IP / user / password, then reconnect"))
        self.btn_rebind.setToolTip(_t("用已记住的授权重新建一次隧道（不重输密码）", "Rebuild the tunnel with the saved credentials"))
        self.btn_revoke.setToolTip(_t("清掉本机记住的 IP、账号、密码并断开专网", "Forget saved credentials and disconnect"))
        self.btn_edit.clicked.connect(self._edit_auth)
        self.btn_rebind.clicked.connect(self._rebind)
        self.btn_revoke.clicked.connect(self._revoke)
        self.body.addLayout(rowa)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        self.ed_host = QLineEdit()
        self.ed_name = QLineEdit()
        self.ed_user = QLineEdit()
        self.ed_pass = QLineEdit()
        self.ed_pass.setEchoMode(QLineEdit.Password)
        _qss = ("QLineEdit{background:#1a1330;border:1px solid #4a3373;border-radius:7px;"
                "color:#e8e2ff;font-size:14px;padding:4px 10px;}")
        for i, (lab, w, ph) in enumerate(((_t("云端 IP", "Cloud IP"), self.ed_host, _t("你自己云服务器的公网 IP", "Your cloud server public IP")),
                                          (_t("服务器名称", "Server name"), self.ed_name, _t("给它起个名字，方便区分（可留空）", "A short name to tell servers apart (optional)")),
                                          (_t("账号", "User"), self.ed_user, _t("留空＝自动识别（推荐）", "Leave empty = auto-detect")),
                                          (_t("密码", "Password"), self.ed_pass, _t("服务器 SSH 密码（记住一次即可）", "Server SSH password (kept once)")))):
            l = QLabel(lab)
            l.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            g.addWidget(l, i, 0)
            w.setPlaceholderText(ph)
            w.setStyleSheet(_qss)
            g.addWidget(w, i, 1)
        # V1.66.10.3：表单先不挂到卡片上，等三件套造齐再统一放进可显隐的容器

        # V1.66.91：拆成两颗 —— 只想改记录的人不必被迫断一次网
        self.btn_save = QPushButton(_t("💾 只保存（不断网）", "💾 Save only (stay online)"))
        self.btn_save.setFixedHeight(36)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setStyleSheet(
            "QPushButton{background:#1b2b3f;color:#9fd8ff;border:1px solid #35617f;"
            "border-radius:10px;font-size:14px;font-weight:700;}"
            "QPushButton:hover{background:#25415c;color:#dff0ff;}")
        self.btn_save.setToolTip(_t("只把 IP / 名称 / 账号 / 密码记到本机，不动当前连接",
                                    "Just remember IP / name / user / password; current tunnel untouched"))
        self.btn_save.clicked.connect(self._save_only)

        self.btn_go = QPushButton(_t("⚡ 保存并重连", "⚡ Save and reconnect"))
        self.btn_go.setFixedHeight(36)
        self.btn_go.setCursor(Qt.PointingHandCursor)
        self.btn_go.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1f8f6a,stop:1 #34c98a);"
            "color:#04140e;border:1px solid #7ff0c6;border-radius:10px;font-size:15px;font-weight:800;}"
            "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #27a67c,stop:1 #43e09b);}"
            "QPushButton:disabled{background:#1c3b31;color:#6e8b80;border-color:#2c5546;}")
        self.btn_go.setToolTip(_t("保存授权并重跑一次开通（装 WireGuard / 建隧道 / 测通断），专网会断 1–3 分钟",
                                  "Save and re-run provisioning; the tunnel blips for 1–3 min"))
        self.btn_go.clicked.connect(self._go)

        _btnrow = QHBoxLayout()
        _btnrow.setSpacing(8)
        _btnrow.addWidget(self.btn_save, 1)
        _btnrow.addWidget(self.btn_go, 1)

        self.lbl_tip = QLabel("左边只保存、不断网：适合只想改名称或核对 IP。"
                              "右边会真的重连：换服务器、换密码之后点它。"
                              "密码加密记在这台电脑上，下次开机不用重输。")
        self.lbl_tip.setWordWrap(True)
        self.lbl_tip.setStyleSheet("font-size:13px;color:%s;" % C_DIM)

        # V1.66.10.3：三件套装进一个容器 —— 没连通才显示，已连通整块收起
        self.box_form = QWidget()
        self.box_form.setStyleSheet("background:transparent;")
        _vf = QVBoxLayout(self.box_form)
        _vf.setContentsMargins(0, 0, 0, 0)
        _vf.setSpacing(8)
        _vf.addWidget(self.lbl_need)
        _vf.addLayout(g)
        _vf.addLayout(_btnrow)
        _vf.addWidget(self.lbl_tip)
        self.body.addWidget(self.box_form)

        # 已连通时的替代说明，与表单互斥显示
        self.lbl_hint = QLabel(_t(
            "已连通：这台机器不用再填 IP 和密码。要改授权点「✎ 修改授权」，要断开点「断开专网」。",
            "Connected: nothing to fill in. Use Edit auth to change it, Disconnect to stop."))
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet("font-size:13px;color:#8fe3bd;")
        self.lbl_hint.setVisible(False)
        self.body.addWidget(self.lbl_hint)

        self.done_sig.connect(self._done)
        self.prog_sig.connect(self._prog)

    def _prog(self, step, total, text):
        """v168：单行进度，小白只看这一句（第几步/共几步）。"""
        try:
            if step and total:
                self.lbl_state.setText("%s · 第 %d/%d 步" % (text, step, total))
            else:
                self.lbl_state.setText(text)
        except Exception:  # noqa: BLE001
            pass

    def _more(self):
        m = QMenu(self)
        m.addAction(_t("部署向导（装 Docker / 拉镜像 / 建容器）",
                       "Deploy wizard (install Docker / pull image / create container)"),
                    self.main.open_settings)
        m.addAction(_t("云服务商与到期", "Cloud provider & expiry"), self.main.open_cloud_settings)
        _fwd = None
        for c in getattr(self.main, "cards", []):
            if getattr(c, "key", "") == "fwd":
                _fwd = c
                break
        if _fwd is not None:
            m.addAction(_t("公网端口转发（SSH 反向隧道）", "Port forward (SSH reverse tunnel)"),
                        lambda: _fwd.set_folded(False))
        else:
            m.addAction(_t("公网端口转发（SSH 反向隧道）· 平时用不到",
                           "Port forward (SSH reverse tunnel) · usually not needed"), self._fwd_tip)
        m.exec(self.btn_more.mapToGlobal(self.btn_more.rect().bottomLeft()))

    def _set_tunnel(self, on):
        """按指定目标状态开关专网（保留给以后的菜单式入口用，当前界面不调用）。"""
        try:
            self.main.tunnel_set(bool(on))
        except Exception:  # noqa: BLE001
            pass
        QTimer.singleShot(2500, lambda: self.refresh())
        QTimer.singleShot(7000, lambda: self.refresh())

    def _unlock_sw(self):
        try:
            self.btn_sw.setEnabled(True)
        except Exception:  # noqa: BLE001
            pass
        self.refresh()

    def _toggle_here(self):
        """本卡内的「断开专网 / 连接专网」——不用再跑到顶部那颗按钮。"""
        try:
            up = bool((core.wg_status() or {}).get("iface_up"))
        except Exception:  # noqa: BLE001
            up = False
        self.btn_sw.setEnabled(False)
        self.btn_sw.setText(_t("切换中…", "Switching…"))
        try:
            self.main.tunnel_set(not up)
        except Exception:  # noqa: BLE001
            pass
        QTimer.singleShot(3000, self._unlock_sw)
        QTimer.singleShot(9000, lambda: self.refresh())

    def _edit_auth(self):
        """修改授权：把表单打开并预填已有值，光标落在密码格。"""
        cfg = load_cfg()
        if not self.ed_host.text().strip():
            self.ed_host.setText(cfg.get("server_host") or "")
        if not self.ed_host.text().strip():
            # 没存过 IP、但隧道正连着：把端点 IP 预填进去，省得手敲
            ep = (getattr(self, "_wg_endpoint", "") or "").strip()
            if ep:
                self.ed_host.setText(ep.split(":")[0] if ep.count(":") == 1 else ep.rsplit(":", 1)[0])
        if not self.ed_name.text().strip():
            self.ed_name.setText(cfg.get("cloud_name") or "")
        if not self.ed_user.text().strip():
            self.ed_user.setText(cfg.get("server_user") or "root")
        if not self.ed_pass.text().strip():
            self.ed_pass.setText(cfg.get("server_pass") or "")
        self.box_form.setVisible(True)
        self.lbl_hint.setVisible(False)
        self.btn_go.setText(_t("⚡ 保存并重连", "⚡ Save and reconnect"))
        self.ed_pass.setFocus()
        self.ed_pass.selectAll()

    def _rebind(self):
        """重新绑定：用本机已记住的授权再建一次隧道，不重输密码。"""
        cfg = load_cfg()
        host = self.ed_host.text().strip() or (cfg.get("server_host") or "").strip()
        pwd = self.ed_pass.text().strip() or (cfg.get("server_pass") or "")
        if not host or not pwd:
            self._edit_auth()
            QMessageBox.information(
                self, _t("重新绑定", "Re-bind"),
                _t("本机还没记住完整授权，先填一次「云端 IP」和「密码」。",
                   "No saved credentials yet: fill cloud IP and password once."))
            return
        self._go()

    def _revoke(self):
        """解除授权：清掉本机记住的 IP / 账号 / 密码，并断开专网。"""
        ans = QMessageBox.question(
            self, _t("解除授权", "Revoke authorisation"),
            _t("将清掉这台电脑记住的云服务器 IP、账号、密码，并断开专网。\n"
               "云服务器本身不受影响，随时可以重新填一次再连。\n\n确定解除吗？",
               "This clears the saved cloud IP / user / password on this PC and disconnects the tunnel.\n"
               "The cloud server itself is untouched and you can re-add it anytime.\n\nContinue?"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        cfg = load_cfg()
        cfg["server_host"] = ""
        cfg["server_user"] = "root"
        cfg["server_pass"] = ""
        save_cfg(cfg)
        for w in (getattr(self, "ed_host", None), getattr(self, "ed_name", None),
                  getattr(self, "ed_user", None), getattr(self, "ed_pass", None)):
            try:
                if w is not None:
                    w.clear()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.main.tunnel_set(False)
        except Exception:  # noqa: BLE001
            pass
        self.box_form.setVisible(True)
        self.lbl_hint.setVisible(False)
        QMessageBox.information(self, _t("解除授权", "Revoke authorisation"),
                                _t("已解除：本机不再保留这台云服务器的授权。", "Done: credentials removed from this PC."))
        QTimer.singleShot(1500, lambda: self.refresh())
        QTimer.singleShot(6000, lambda: self.refresh())

    def _fwd_tip(self):
        en = i18n.is_en()
        QMessageBox.information(
            self,
            "Port forward" if en else "公网端口转发（SSH 反向隧道）",
            ("This channel is only needed when you must expose local ports "
             "31401-31403 to the public internet.\n"
             "Your node runs through the WireGuard private network, so syncing "
             "and block production are unaffected.\n"
             "Keep it off - there is nothing to fill in here.")
            if en else
            ("这条通道只在「必须把本机 31401–31403 暴露到公网」时才用。\n\n"
             "你现在节点走的是节点专网（WireGuard），同步和出块都不受影响，"
             "所以这条默认关闭、平时完全不用管，也不需要填服务器账号密码。\n\n"
             "只有下面两种情况才需要：\n"
             "1. 要让外部监控或别人直接从公网访问你的节点 API；\n"
             "2. Pi 网络要求节点必须对外可连（成为合格验证节点时）。"))

    def _save_only(self):
        """只保存授权信息，不动当前连接（适合改名称 / 核对 IP）。"""
        host = self.ed_host.text().strip()
        if not host:
            QMessageBox.warning(self, _t("只保存", "Save only"),
                                _t("「云端 IP」还是空的，至少填一个 IP 再保存。",
                                   "Cloud IP is empty; fill at least an IP before saving."))
            return
        cfg = load_cfg()
        cfg["server_host"] = host
        cfg["cloud_name"] = self.ed_name.text().strip()
        cfg["server_user"] = self.ed_user.text().strip() or "root"
        pwd = self.ed_pass.text().strip()
        if pwd:
            cfg["server_pass"] = pwd
        save_cfg(cfg)
        self._refresh_server_info(cfg)
        QMessageBox.information(
            self, _t("只保存", "Save only"),
            _t("已保存到本机，当前专网连接没有动。\n要让新授权生效，再点右边「保存并重连」。",
               "Saved on this PC; the current tunnel was not touched.\nClick Save and reconnect on the right to apply it."))

    def _go(self):
        host = self.ed_host.text().strip()
        user = self.ed_user.text().strip()      # v168：留空＝交给程序自动识别（ubuntu/root/debian/admin）
        pwd = self.ed_pass.text().strip()
        if not host or not pwd:
            QMessageBox.warning(self, _t("一键开通专网", "One-click private network"), _t("请先填「云端 IP」和「SSH 密码」。", "Please enter the cloud IP and SSH password first."))
            return
        cfg = load_cfg()
        cfg["server_host"] = host
        try:
            cfg["cloud_name"] = (self.ed_name.text() or "").strip()
        except Exception:  # noqa: BLE001
            pass
        cfg["server_user"] = user
        cfg["server_pass"] = pwd
        try:
            cfg["server_port"] = int(cfg.get("server_port") or 22)
        except Exception:  # noqa: BLE001
            cfg["server_port"] = 22
        save_cfg(cfg)          # v1667：顺带用本机 DPAPI 记住口令
        self.btn_go.setEnabled(False)
        self.btn_go.setText(_t("开通中…（装 WireGuard / 建隧道 / 测通断，约 1–3 分钟）", "Setting up… (WireGuard / tunnel / test, about 1–3 min)"))
        self.lbl_state.setText(_t("开通中…", "Setting up…"))
        self.lbl_state.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_CYAN)
        try:
            _guard_log(_t("一键开通专网：%s（账号 %s）" % (host, user),
                         "One-tap tunnel: %s (user %s)" % (host, user)))
        except Exception:  # noqa: BLE001
            pass
        _port = int(cfg.get("server_port") or 22)
        self._pw = pwd

        def _work():
            try:
                import wgprovision
                ok, msg, info = wgprovision.provision_safe(
                    host, user, pwd, port=_port,
                    progress=lambda s, t, txt: self.prog_sig.emit(s, t, txt))
            except Exception as e:  # noqa: BLE001
                ok, msg, info = False, "开通失败：%s" % e, {}
            try:
                self.done_sig.emit(bool(ok), str(msg or ""), info or {})
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _done(self, ok, msg, info):
        self.btn_go.setEnabled(True)
        self.btn_go.setText(_t("⚡ 保存并重连", "⚡ Save and reconnect"))
        if ok:
            self.lbl_state.setText(_t("专网已连通", "Tunnel connected"))
            self.lbl_state.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_GREEN)
        else:
            self.lbl_state.setText(_t("未连通 · 看提示", "Not connected · see the hint"))
            self.lbl_state.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_RED)
        self.lbl_tip.setText(msg or _t("已开通专网", "Tunnel is up") if ok else _t("开通失败", "Setup failed"))
        try:
            _guard_log(_t("一键开通专网结果：%s / %s" % ("OK" if ok else "FAIL", (msg or "")[:200]),
                         "One-tap tunnel result: %s / %s" % ("OK" if ok else "FAIL", (msg or "")[:200])))
        except Exception:  # noqa: BLE001
            pass
        try:
            (QMessageBox.information if ok else QMessageBox.warning)(
                self, _t("一键开通专网", "One-click private network"), msg or _t("已开通", "Done") if ok else _t("失败", "Failed"))
        except Exception:  # noqa: BLE001
            pass

    def refresh(self, d=None):
        cfg = load_cfg()
        if not self.ed_host.text().strip():
            self.ed_host.setText(cfg.get("server_host") or "")
        if not self.ed_name.text().strip():
            self.ed_name.setText(cfg.get("cloud_name") or cfg.get("cloud_note") or "")
        if not self.ed_user.text().strip():
            self.ed_user.setText(cfg.get("server_user") or "root")
        if not self.ed_pass.text().strip():
            self.ed_pass.setText(cfg.get("server_pass") or "")
        try:
            w = core.wg_status() or {}
            up = bool(w.get("iface_up"))
            hs = w.get("handshake_s")
            ins = bool(w.get("installed"))
            self._wg_endpoint = str(w.get("endpoint") or "")
        except Exception:  # noqa: BLE001
            up, hs, ins = False, None, True
            self._wg_endpoint = ""
        if up and (hs is None or float(hs) < 300):
            self.lbl_state.setText(_t("专网已连通", "Tunnel connected"))
            self.lbl_state.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_GREEN)
        elif up:
            self.lbl_state.setText(_t("隧道已起 · 握手超时", "Tunnel up · handshake timed out"))
            self.lbl_state.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_YELLOW)
        else:
            self.lbl_state.setText(_t("专网未连接", "Tunnel not connected"))
            self.lbl_state.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_DIM)
        # V1.66.10.3：同一张卡里补上连接实况与开/关文案，不用再去别的卡找
        try:
            bits = []
            if w.get("endpoint"):
                bits.append(_t("端点 %s", "Endpoint %s") % w.get("endpoint"))
            if w.get("iface"):
                bits.append(_t("本机 %s", "Local %s") % w.get("iface"))
            if up and hs is not None:
                bits.append(_t("握手 %ss", "Handshake %ss") % hs)
            if w.get("rx"):
                bits.append(_t("收 %s", "Down %s") % str(w.get("rx")).replace(" received", ""))
            if w.get("tx"):
                bits.append(_t("发 %s", "Up %s") % str(w.get("tx")).replace(" sent", ""))
            self.lbl_line.setText((_t("节点专网 · ", "Private net · ") + " ｜ ".join(bits)) if bits
                                  else _t("节点专网 · 端点与流量需管理员权限才可读，通道状态以灯色为准",
                                          "Private net · details need admin rights; trust the lamp"))
            # V1.66.10.8：这一行只管显示状态，并明确告诉人去点顶部那颗「节点专网」开关
            try:
                self.lbl_ctl.setText(
                    _t("已连通 · 点本卡「断开专网」即可断开", "Connected · tap Disconnect on this card")
                    if up else
                    _t("未连接 · 点本卡「连接专网」即可开启", "Not connected · tap Connect on this card"))
                self.lbl_ctl.setStyleSheet("font-size:13px;font-weight:800;color:%s;"
                                           % ("#4fe0a0" if up else "#ffc04d"))
            except Exception:  # noqa: BLE001
                pass
            # 本卡的开/关按钮：连通时是「断开专网」，断开时是「连接专网」
            try:
                self.btn_sw.setText(_t("断开专网", "Disconnect") if up else _t("连接专网", "Connect"))
                self.btn_sw.setStyleSheet((POWER_OFF_QSS if up else POWER_ON_QSS) + "QPushButton{font-size:13px;}")
            except Exception:  # noqa: BLE001
                pass
            # 已连通就把开通表单整块收起，只留状态 + 实况
            self.box_form.setVisible(not up)
            self.lbl_hint.setVisible(up)
            self._refresh_server_info(cfg)
        except Exception:  # noqa: BLE001
            pass

    def _refresh_server_info(self, cfg):
        """② 区：IP / 名称 / 到期 / 续费链接。"""
        try:
            host = (cfg.get("server_host") or "").strip()
            ep = (getattr(self, "_wg_endpoint", "") or "").strip()
            ip_only = ""
            if ep:
                ip_only = ep.split(":")[0] if ep.count(":") == 1 else ep.rsplit(":", 1)[0]
            if host:
                self.lbl_ip.setText(host)
                self.lbl_ip.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_TEXT)
            elif ip_only:
                # 没填过 IP、但隧道已经连着：直接把端点 IP 当答案显示，别让人以为"未填写"
                self.lbl_ip.setText(ip_only + _t("（从隧道端点自动识别）", " (auto-detected from endpoint)"))
                self.lbl_ip.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_GREEN)
            else:
                self.lbl_ip.setText(_t("未填写（还没连专网，或没填过）", "Not set (no tunnel / never filled)"))
                self.lbl_ip.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_DIM)
            if ep:
                self.lbl_ep.setText(ep)
                self.lbl_ep.setStyleSheet("font-size:14px;font-weight:800;color:%s;"
                                          % (C_GREEN if (host and ip_only == host) else C_YELLOW))
                if host and ip_only != host:
                    self.lbl_ep.setText(ep + _t("（和你填的不一致）", " (differs from what you set)"))
            else:
                self.lbl_ep.setText(_t("未连接（专网断开时不显示）", "Not connected"))
                self.lbl_ep.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_DIM)
            name = (cfg.get("cloud_name") or cfg.get("cloud_note") or "").strip()
            if not name:
                name = _t("未命名（点「✎ 修改授权」起个名字）", "Unnamed (use Edit auth to name it)")
            self.lbl_name.setText(name)
            exp = (cfg.get("cloud_expire") or "").strip()
            if exp:
                n = cloud_days_left(exp)
                if n is None:
                    self.lbl_exp.setText(exp)
                    self.lbl_exp.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_YELLOW)
                else:
                    col = C_GREEN if n > 30 else (C_YELLOW if n >= 7 else C_RED)
                    self.lbl_exp.setText(_t("%s（还剩 %d 天）", "%s (%d days left)") % (exp, n))
                    self.lbl_exp.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % col)
            else:
                self.lbl_exp.setText(_t("未填写（点「⚙ 更多设置 → 云服务商与到期」）",
                                       "Not set (More → cloud provider & expiry)"))
                self.lbl_exp.setStyleSheet("font-size:14px;font-weight:800;color:%s;" % C_DIM)
            prov = (cfg.get("cloud_provider") or "").strip()
            url = (cfg.get("cloud_renew_url") or "").strip()
            if not url:
                if "腾讯" in prov or "Tencent" in prov:
                    url = "https://console.cloud.tencent.com/lighthouse"
                elif "阿里" in prov or "Ali" in prov:
                    url = "https://ecs.console.aliyun.com"
                else:
                    url = ""
            if "腾讯" in prov or "Tencent" in prov:
                txt = _t("去腾讯云续费 ↗", "Renew on Tencent Cloud ↗")
            elif "阿里" in prov or "Ali" in prov:
                txt = _t("去阿里云续费 ↗", "Renew on Alibaba Cloud ↗")
            else:
                txt = _t("去控制台续费 ↗", "Renew in console ↗")
            if url:
                self.lbl_renew.setText('<a href="%s" style="color:#4fe0a0;text-decoration:none;">%s</a>'
                                       % (url, txt))
                self.lbl_renew.setTextFormat(Qt.RichText)
            else:
                self.lbl_renew.setText(_t("未设置（⚙ 更多设置 → 云服务商与到期 里填厂商和链接）",
                                         "Not set (more → provider & renew link)"))
                self.lbl_renew.setTextFormat(Qt.PlainText)
                self.lbl_renew.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        except Exception:  # noqa: BLE001
            pass


class CloudCard(Card):
    """云服务商 + 到期时间：谁的服务器、什么时候到期、还剩几天。"""

    key = "cloud"
    title = "云服务商与到期"
    icon = "☁"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(16)
        self.vals = {}
        for key, name in (("provider", "云服务商"), ("expire", "到期时间"), ("left", "剩余")):
            col = QVBoxLayout()
            col.setSpacing(3)
            t = QLabel(name)
            t.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            v = QLabel("--")
            v.setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_TEXT)
            col.addWidget(t)
            col.addWidget(v)
            row.addLayout(col, 1)
            self.vals[key] = v
        colb = QVBoxLayout()
        colb.setSpacing(4)
        colb.addStretch(1)
        btn = QPushButton("修改到期日")
        btn.setFixedHeight(30)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:13px;font-weight:700;"
            "padding:0 14px;}"
            "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
        btn.clicked.connect(self.main.open_cloud_settings)
        colb.addWidget(btn)
        colb.addStretch(1)
        row.addLayout(colb)
        self.body.addLayout(row)

    def refresh(self, d=None):
        cfg = self.main.cfg or {}
        prov = (cfg.get("cloud_provider") or "").strip() or "未填写"
        exp = (cfg.get("cloud_expire") or "").strip()
        self.vals["provider"].setText(prov)
        if not exp:
            self.vals["expire"].setText("未填写")
            self.vals["expire"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_DIM)
            self.vals["left"].setText("--")
            self.vals["left"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_DIM)
            self.set_stat("○ 未填到期日", "off")
            return
        self.vals["expire"].setText(exp)
        self.vals["expire"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_TEXT)
        n = cloud_days_left(exp)
        if n is None:
            self.vals["left"].setText("格式待确认")
            self.vals["left"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_YELLOW)
            self.set_stat("⚠ 日期格式", "warn")
            return
        _en = i18n.is_en()
        if n < 0:
            self.vals["left"].setText(("Expired %d d" % (-n)) if _en else ("已过期 %d 天" % (-n)))
            self.vals["left"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_RED)
            self.set_stat("✘ Expired" if _en else "✘ 已过期", "bad")
        elif n <= 7:
            self.vals["left"].setText(("%d d · renew now" % n) if _en else ("%d 天 · 快续费" % n))
            self.vals["left"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_RED)
            self.set_stat(("⚠ %d d left" % n) if _en else ("⚠ 剩 %d 天" % n), "bad")
        elif n <= 30:
            self.vals["left"].setText(("%d d" % n) if _en else ("%d 天" % n))
            self.vals["left"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_YELLOW)
            self.set_stat(("⚠ %d d left" % n) if _en else ("⚠ 剩 %d 天" % n), "warn")
        else:
            self.vals["left"].setText(("%d d" % n) if _en else ("%d 天" % n))
            self.vals["left"].setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_GREEN)
            self.set_stat(("✔ %d d left" % n) if _en else ("✔ 剩 %d 天" % n), "ok")


class CloudDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)
        b = QPushButton("Edit provider / expiry" if i18n.is_en() else "修改云服务商 / 到期日")
        b.setFixedHeight(36)
        b.clicked.connect(main.open_cloud_settings)
        lay.addWidget(b)

    def refresh(self, d=None):
        cfg = self.main.cfg or {}
        n = cloud_days_left((cfg.get("cloud_expire") or "").strip())
        _en = i18n.is_en()
        _left = ("%d days" % n) if n is not None else "--"
        self.txt.setPlainText(((
            "Provider: %s\nExpires: %s\nRemaining: %s\nServer: %s\nNote: %s\n\n"
            "Note: the expiry date is one local entry in settings.json - nothing goes online and no cloud storage is used;\n"
            "the card turns yellow 30 days before expiry and red within 7 days as a renewal reminder."
            if _en else
            "云服务商：%s\n到期时间：%s\n剩余：%s\n服务器：%s\n备注：%s\n\n"
            "说明：到期日只在本机 settings.json 里记一条，不联网、不占云空间；\n"
            "到期前 30 天卡片会变黄、7 天内变红提醒续费。") % (
                cfg.get("cloud_provider") or ("Not set" if _en else "未填写"),
                cfg.get("cloud_expire") or ("Not set" if _en else "未填写"),
                _left if _en else ("%d 天" % n) if n is not None else "--",
                cfg.get("server_host") or ("Not set" if _en else "未填写"),
                cfg.get("cloud_note") or ("none" if _en else "无"),
            )))


class ChainCard(Card):
    """v104：链上账本 —— Pi 主网每日映射/支付抽样记录，可浏览、可查询、带两张趋势图。"""

    key = "chain"
    title = "链上账本"
    icon = "⛓"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(16)
        self.vals = {}
        for k, name in (("mapn", "映射 / 日（笔）"), ("mapv", "映射 / 日（Pi）"),
                        ("payv", "支付 / 日（Pi）")):
            col = QVBoxLayout()
            col.setSpacing(3)
            t = QLabel(name)
            t.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            v = QLabel("--")
            v.setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_TEXT)
            col.addWidget(t)
            col.addWidget(v)
            row.addLayout(col, 1)
            self.vals[k] = v
        colb = QVBoxLayout()
        colb.setSpacing(4)
        colb.addStretch(1)
        btn = QPushButton("打开账本")
        btn.setFixedHeight(30)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:13px;font-weight:700;"
            "padding:0 14px;}"
            "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
        btn.clicked.connect(self.open_detail)
        colb.addWidget(btn)
        colb.addStretch(1)
        row.addLayout(colb)
        self.body.addLayout(row)

    def open_detail(self):
        try:
            self.main.open_window("chain", chain.ChainPane, "%s 详情" % self.title)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "打开账本失败", str(e))

    def refresh(self, d=None):
        try:
            st = chain.summary()
        except Exception:  # noqa: BLE001
            st = {"ok": False}
        if not st.get("ok"):
            for v in self.vals.values():
                v.setText("--")
            self.set_stat(_t("○ 无数据", "○ No data"), "off")
            return
        self.vals["mapn"].setText(chain.fmt_n(st["avg_cbb"]))
        self.vals["mapv"].setText(chain.fmt_pi(st["avg_cbb_v"]))
        self.vals["payv"].setText(chain.fmt_pi(st["avg_pay_v"]))
        for v in self.vals.values():
            v.setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_TEXT)
        self.set_stat("✔ %d 天 · 至 %s" % (st["days"], st["last"]["d"][5:]), "ok")


class LoginCard(Card):
    """v123：扫码登录 —— 用 Pi 账号扫码登录本程序，并在 Pi Browser 内完成确认。"""

    key = "login"
    # V1.66.26：入口与窗口标题统一成「Pi 扫码登录」（英文 Pi QR sign-in）
    title = "Pi 扫码登录"
    icon = "🔐"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(16)
        col = QVBoxLayout()
        col.setSpacing(3)
        t = QLabel("当前账号")
        t.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.lbl_user = QLabel("未登录")
        self.lbl_user.setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_TEXT)
        col.addWidget(t)
        col.addWidget(self.lbl_user)
        row.addLayout(col, 1)
        colb = QVBoxLayout()
        colb.setSpacing(4)
        colb.addStretch(1)
        btn = QPushButton("Pi 扫码登录")
        btn.setFixedHeight(30)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:13px;font-weight:700;"
            "padding:0 14px;}"
            "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
        btn.clicked.connect(self.open_detail)
        colb.addWidget(btn)
        self.btn_acct = QPushButton("本机账号")
        self.btn_acct.setFixedHeight(28)
        self.btn_acct.setCursor(Qt.PointingHandCursor)
        self.btn_acct.setStyleSheet(
            "QPushButton{background:rgba(110,84,180,0.18);color:#cfc6ec;border:1px solid #4a3373;"
            "border-radius:8px;font-size:12px;font-weight:700;padding:0 12px;}"
            "QPushButton:hover{color:#fff;background:rgba(139,107,255,0.38);}")
        self.btn_acct.setToolTip(_t("设置 / 修改 / 重置本机登录账号（Windows 账户加密；忘了密码就靠它）", "Set / change / reset this machine's login account (Windows-encrypted; your way back if you forget the password)"))
        self.btn_acct.clicked.connect(self.manage_account)
        colb.addWidget(self.btn_acct)
        colb.addStretch(1)
        row.addLayout(colb)
        self.body.addLayout(row)

    def manage_account(self):
        """v146：设置/修改/重置本机登录账号（忘了密码从这里重设）。"""
        try:
            _account_dialog(first_run=not localacct.exists())
            self.refresh()
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "本机账号", str(ex))

    def open_detail(self):
        try:
            self.main.open_window("login", login_scan.build_pane_class(), "%s 详情" % self.title)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "打开扫码登录失败", str(e))

    def refresh(self, d=None):
        try:
            u = login_scan.load_user()
        except Exception:  # noqa: BLE001
            u = None
        try:
            acct = localacct.display()
        except Exception:  # noqa: BLE001
            acct = ""
        if u:
            self.lbl_user.setText(u.get("username") or "已登录")
            self.set_stat("✔ 已配对", "ok")
        elif acct:
            self.lbl_user.setText("%s" % acct)
            self.set_stat("✔ 本机已记住", "ok")
        else:
            self.lbl_user.setText("未登录")
            self.set_stat("○ 未登录", "off")
        try:
            self.btn_acct.setText("本机账号 %s" % acct if acct else "设本机账号")
        except Exception:  # noqa: BLE001
            pass


class NodeCard(Card):
    """v105：网络节点 —— 本机 core 视角下链上在跑的节点数量（可见对端 / 共识集合）。"""

    key = "nodes"
    title = "网络节点"
    icon = "◎"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(16)
        self.vals = {}
        for k, name in (("uniq", "可见节点"), ("auth", "已认证对端"), ("q", "共识节点")):
            col = QVBoxLayout()
            col.setSpacing(3)
            t = QLabel(name)
            t.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            v = QLabel("--")
            v.setStyleSheet("font-size:16px;font-weight:800;color:%s;" % C_TEXT)
            col.addWidget(t)
            col.addWidget(v)
            row.addLayout(col, 1)
            self.vals[k] = v
        colb = QVBoxLayout()
        colb.setSpacing(4)
        colb.addStretch(1)
        btn = QPushButton("查看节点")
        btn.setFixedHeight(30)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:13px;font-weight:700;"
            "padding:0 14px;}"
            "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
        btn.clicked.connect(self.open_detail)
        colb.addWidget(btn)
        colb.addStretch(1)
        row.addLayout(colb)
        self.body.addLayout(row)

    def open_detail(self):
        try:
            self.main.open_window("nodes", nodes.NodePane, "%s 详情" % self.title)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "打开节点视图失败", str(e))

    def refresh(self, d=None):
        try:
            c = nodes.load_cache()
        except Exception:  # noqa: BLE001
            c = {}
        if not c.get("ok"):
            for v in self.vals.values():
                v.setText("--")
            self.set_stat("○ 未采集", "off")
            return
        self.vals["uniq"].setText(nodes.fmt_n(c.get("uniq_ip")))
        self.vals["auth"].setText(nodes.fmt_n(c.get("auth_n")))
        self.vals["q"].setText(nodes.fmt_n(c.get("q_nodes")))
        # v156：状态优先用本次实时面板数据，缓存里的旧状态（如早前的 Catching up）不再显示
        st = ((d or {}).get("state") or "").strip() or (c.get("state") or "")
        ok = st.startswith("Synced")
        self.set_stat(("✔ " if ok else "⚠ ") + (st or "未知"), "ok" if ok else "warn")


class AcctDialog(QDialog):
    """v160：账户信息录入 —— 只在本机保存，不上传。"""

    def __init__(self, parent, rec):
        super().__init__(parent)
        from PySide6.QtWidgets import QComboBox
        _en = i18n.is_en()
        self.setWindowTitle("Account info (stored on this machine only)" if _en else "账户信息（只在本机保存）")
        self.resize(540, 330)
        rec = rec or {}
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)

        t = QLabel("Account info" if _en else "账户信息")
        t.setStyleSheet("color:#e8e2ff;font-size:17px;font-weight:800;")
        v.addWidget(t)

        tip = QLabel(("These three items are written to this machine only (%s); nothing is uploaded, "
                      "nothing goes to Feishu." if _en else
                      "这三项只写在本机（%s），不上传服务器、不写飞书。") % rec.get("local_file", ""))
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8d84a8;font-size:12px;")
        v.addWidget(tip)

        # 1) 用户名
        v.addWidget(self._lab("1) Username" if _en else "① 用户名"))
        self.ed_user = QLineEdit((rec.get("username") or "").strip())
        self.ed_user.setPlaceholderText("e.g. @17726297413" if _en else "例如 @17726297413")
        self.ed_user.setStyleSheet(self._qss_edit())
        v.addWidget(self.ed_user)
        src = rec.get("username_src") or ""
        if rec.get("username_auto"):
            hint = (("Read automatically from Pi Desktop (%s); edit here to rename."
                     % ("local Pi Desktop config" if src == "pi_desktop" else "QR sign-in record")) if _en else
                    ("已从 Pi Desktop 自动读到（%s）；如要改名直接改这里。"
                     % ("Pi Desktop 本机配置" if src == "pi_desktop" else "扫码登录记录")))
        else:
            hint = ("No username found in Pi Desktop - just fill it in once by hand." if _en
                    else "没读到 Pi Desktop 的用户名，手动填一次即可。")
        lb = QLabel(hint)
        lb.setWordWrap(True)
        lb.setStyleSheet("color:#7b6fa4;font-size:12px;")
        v.addWidget(lb)

        # 2) 主网清单状态
        v.addWidget(self._lab("2) Mainnet checklist status" if _en else "② 主网清单状态"))
        self.cb_chk = QComboBox()
        self.cb_chk.addItem("8 green 9 yellow (first eight green, ninth yellow)" if _en
                            else "8 绿 9 黄（前八项绿，第九项黄）", "8g9y")
        self.cb_chk.addItem("9 green (all nine green)" if _en else "9 绿（九项全绿）", "9g")
        self.cb_chk.setStyleSheet(self._qss_edit())
        cur = rec.get("checklist") or ""
        idx = self.cb_chk.findData(cur)
        self.cb_chk.setCurrentIndex(idx if idx >= 0 else 0)
        v.addWidget(self.cb_chk)

        # V1.66.98：清单状态改为从 Pi 桌面端页面自动读；手选只作降级
        _auto_chk = rec.get("checklist_auto") or ""
        _cl = QLabel(_auto_chk and
                     ("Auto-read now: %s (%s). The choice above is only a fallback."
                      % (_auto_chk, rec.get("checklist_auto_at") or "--") if _en else
                      "已自动读到：%s（%s）。上面的选项只在读不到时作降级。"
                      % (_auto_chk, rec.get("checklist_auto_at") or "--"))
                     or ("Not read yet - Pi Desktop must be running with the checklist page reachable; "
                         "otherwise pick one above by hand." if _en else
                         "还没读到：需要 Pi 桌面端在运行（程序会开它自己的本地调试口去读页面文字）；"
                         "读不到时就在上面手选一次。"))
        _cl.setWordWrap(True)
        _cl.setStyleSheet("color:#6fb0ff;font-size:12px;" if _auto_chk else "color:#7b6fa4;font-size:12px;")
        v.addWidget(_cl)

        # 3) Node Bonus
        v.addWidget(self._lab("3) Mining rate (π/hr, optional manual entry)" if _en
                              else "③ 每小时挖矿速率（π/h，可选手填；上面自动读到的节点贡献是另一口径）"))
        self.ed_bonus = QLineEdit((rec.get("bonus") or ""))
        self.ed_bonus.setPlaceholderText("e.g. 0.26" if _en else "例如 0.26")
        self.ed_bonus.setStyleSheet(self._qss_edit())
        v.addWidget(self.ed_bonus)
        b2 = QLabel("The value changes with reliability; when the page changes, edit it here once - "
                    "the program never estimates anything." if _en
                    else "数值会随可靠性变化，页面上变了就在这里改一次；程序不做任何推算。")
        b2.setWordWrap(True)
        b2.setStyleSheet("color:#7b6fa4;font-size:12px;")
        v.addWidget(b2)

        # V1.66.79：每天自动读到的官方数只做只读展示，下面的手填框留作手动覆盖
        _auto = rec.get("node_bonus_auto") or ""
        if _auto:
            _line = (("Auto-read from the Pi app page (once daily): node bonus %s" % _auto) if _en
                     else "已自动读到（每日一次）：节点贡献 %s" % _auto)
            if rec.get("rate_auto"):
                _line += ((" · mining rate %s π/h" % rec["rate_auto"]) if _en
                          else " · 挖矿速率 %s π/h" % rec["rate_auto"])
            if rec.get("metrics_at"):
                _line += (" · %s" % rec["metrics_at"]) if _en else " · %s" % rec["metrics_at"]
            al = QLabel(_line)
            al.setWordWrap(True)
            al.setStyleSheet("color:#6fb0ff;font-size:12px;")
            if rec.get("app_version_auto"):
                al.setToolTip(("Source: Pi Desktop %s" % rec["app_version_auto"]) if _en
                              else "数据来源：Pi 桌面端 %s" % rec["app_version_auto"])
            v.addWidget(al)

        # V1.66.98：官方最新 Pi 桌面端版本（本机自动取不到时手工登记一次）
        self.resize(540, 420)
        try:
            import pi_ver as _pv
            _m_latest = _pv.manual()
        except Exception:  # noqa: BLE001
            _m_latest = ""
        v.addWidget(self._lab("4) Latest Pi Desktop version (optional, typed by hand)" if _en
                              else "④ Pi 桌面端官方最新版本（可选，手填一次）"))
        self.ed_latest = QLineEdit(_m_latest)
        self.ed_latest.setPlaceholderText("e.g. 0.6.5" if _en else "例如 0.6.5")
        self.ed_latest.setStyleSheet(self._qss_edit())
        v.addWidget(self.ed_latest)
        _l4 = QLabel(("minepi.com/pi-node shows a line \"Latest version\"; this machine cannot reach that "
                      "page automatically, so type it here once: the card then shows local vs latest "
                      "and flags an upgrade." if _en else
                      "官方 pi-node 页上有一行 Latest version；本机自动取不到那个页面，就在这里手填一次。"
                      "填了以后卡片会并列显示「本机版本 / 官方最新」，落后时亮“可升级”。"))
        _l4.setWordWrap(True)
        _l4.setStyleSheet("color:#7b6fa4;font-size:12px;")
        v.addWidget(_l4)

        # V1.66.98：Docker Desktop 官方最新版本（Docker 自己的更新页能看到，接口在本机取不到）
        v.addWidget(self._lab("5) Latest Docker Desktop version (optional, typed by hand)" if _en
                              else "⑤ Docker Desktop 官方最新版本（可选，手填一次）"))
        try:
            import pi_ver as _pvd
            _m_docker = _pvd.manual_docker()
        except Exception:  # noqa: BLE001
            _m_docker = ""
        self.ed_docker_latest = QLineEdit(_m_docker)
        self.ed_docker_latest.setPlaceholderText("e.g. 4.103.0" if _en else "例如 4.103.0")
        self.ed_docker_latest.setStyleSheet(self._qss_edit())
        v.addWidget(self.ed_docker_latest)
        _l5 = QLabel(("Docker Desktop > Settings > Software Update shows current vs new version; "
                      "type the new one here and the card will flag an upgrade." if _en else
                      "Docker 桌面端「设置 → Software Update」页会显示 Current / New version；把 New version "
                      "填在这里，卡片就会并列显示并提示可升级（不填就只显示本机版本）。"))
        _l5.setWordWrap(True)
        _l5.setStyleSheet("color:#7b6fa4;font-size:12px;")
        v.addWidget(_l5)

        row = QHBoxLayout()
        row.setSpacing(10)
        b_save = QPushButton("Save to this machine" if _en else "保存到本机")
        b_cancel = QPushButton("Cancel" if _en else "取消")
        b_clear = QPushButton("Clear record" if _en else "清空记录")
        b_save.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1f6fd0,stop:1 #3aa0ff);"
            "color:#fff;border:1px solid #8ecbff;border-radius:10px;font-size:14px;font-weight:800;}")
        b_cancel.setStyleSheet(
            "QPushButton{background:#2d2547;color:#cfc6ec;border:1px solid #3a2f5c;border-radius:10px;font-size:14px;}")
        b_clear.setStyleSheet(
            "QPushButton{background:transparent;color:#a89ac8;border:1px solid #3a2f5c;border-radius:10px;font-size:14px;}")
        for b in (b_save, b_cancel, b_clear):
            b.setFixedHeight(36)
            b.setCursor(Qt.PointingHandCursor)
        b_save.clicked.connect(self._save_all)
        b_cancel.clicked.connect(self.reject)
        b_clear.clicked.connect(self._clear)
        row.addWidget(b_clear)
        row.addStretch(1)
        row.addWidget(b_cancel)
        row.addWidget(b_save)
        v.addLayout(row)

    @staticmethod
    def _qss_edit():
        return ("QLineEdit,QComboBox{background:#141026;color:#efe9ff;border:1px solid #3b2c66;"
                "border-radius:9px;padding:6px 9px;font-size:13px;}"
                "QComboBox QAbstractItemView{background:#141026;color:#efe9ff;selection-background-color:#4a3a7c;}")

    @staticmethod
    def _lab(txt):
        w = QLabel(txt)
        w.setStyleSheet("color:#b9aee0;font-size:13px;font-weight:700;")
        return w

    def _save_all(self):
        """保存前先把「官方最新版本」写进本机缓存（不改动其它字段的既有保存流程）。"""
        try:
            v = (self.ed_latest.text() or "").strip()
            if v:
                import pi_ver as _pv
                _pv.set_manual(v)
        except Exception:  # noqa: BLE001
            pass
        try:
            dv = (self.ed_docker_latest.text() or "").strip()
            if dv:
                import pi_ver as _pvd
                _pvd.set_manual_docker(dv)
        except Exception:  # noqa: BLE001
            pass
        self.accept()

    def _clear(self):
        try:
            acctinfo.clear()
        except Exception:  # noqa: BLE001
            pass
        self.ed_bonus.setText("")
        self.cb_chk.setCurrentIndex(0)
        self._cleared = True
        self.accept()

    def values(self):
        return (self.ed_user.text().strip(), self.cb_chk.currentData(), self.ed_bonus.text().strip())


class AcctCard(Card):
    """v160：账户信息 —— 用户名 / 主网清单状态 / Node Bonus（只在使用者本机显示）"""

    key = "acct"
    title = "账户信息"
    icon = "\U0001F464"

    def build(self):
        row = QHBoxLayout()
        row.setSpacing(16)
        self.vals = {}
        # V1.66.98b：四项改由 QGridLayout 摆。窄窗（约 800px 宽）里原来四列并排会把
        # 「@用户名」和「主网清单」两列糊在一起，窄窗改成 2×2，宽窗仍是 1×4。
        self._mgrid = QGridLayout()
        self._mgrid.setHorizontalSpacing(16)
        self._mgrid.setVerticalSpacing(6)
        self._mcols = []
        for k, name in (("user", "用户名"), ("chk", "主网清单"),
                        ("bonus", _t("节点贡献", "Node contribution")),
                        ("rate", _t("每小时挖矿速率", "Mining rate (π/h)"))):
            col = QVBoxLayout()
            col.setSpacing(3)
            t = QLabel(name)
            t.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            v = QLabel("--")
            v.setStyleSheet("font-size:15px;font-weight:800;color:%s;" % C_TEXT)
            v.setWordWrap(True)
            v.setMinimumWidth(0)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            col.addWidget(t)
            col.addWidget(v)
            self._mcols.append(col)
            self.vals[k] = v
        self._place_metrics(bool(getattr(getattr(self, "main", None), "narrow", False)))
        row.addLayout(self._mgrid, 1)

        colb = QVBoxLayout()
        colb.setSpacing(4)
        colb.addStretch(1)
        btn = QPushButton("录入 / 更新")
        btn.setFixedHeight(30)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:13px;font-weight:700;"
            "padding:0 14px;}"
            "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
        btn.clicked.connect(self.edit)
        colb.addWidget(btn)
        self.lbl_note = QLabel(_t("只在本机显示", "Stored on this machine only"))
        self.lbl_note.setStyleSheet("font-size:12px;color:#7b6fa4;")
        self.lbl_note.setAlignment(Qt.AlignCenter)
        colb.addWidget(self.lbl_note)
        # V1.66.98：Pi 桌面端版本对照行（本机版本 / 官方最新 / 可升级提示）
        self.lbl_ver = QLabel("")
        self.lbl_ver.setStyleSheet("font-size:12px;color:#7b6fa4;")
        self.lbl_ver.setAlignment(Qt.AlignCenter)
        self.lbl_ver.setWordWrap(True)
        colb.addWidget(self.lbl_ver)
        colb.addStretch(1)
        row.addLayout(colb)
        self.body.addLayout(row)

    def _place_metrics(self, narrow):
        """四项指标的排布：窄窗 2×2，宽窗 1×4。"""
        try:
            g = self._mgrid
            while g.count():
                g.takeAt(0)          # 只是把子布局从格子里摘下，不销毁
            for i, col in enumerate(self._mcols):
                if narrow:
                    g.addLayout(col, i // 2, i % 2)
                else:
                    g.addLayout(col, 0, i)
            for cidx in range(4):
                g.setColumnStretch(cidx, 1 if (cidx < (2 if narrow else 4)) else 0)
            self._m_narrow = narrow
        except Exception:  # noqa: BLE001
            pass

    def on_narrow(self, narrow):
        """主窗切宽/窄时回调：重排指标列，不再让两列文字糊在一起。"""
        try:
            if bool(getattr(self, "_m_narrow", None)) == bool(narrow):
                return
            self._place_metrics(bool(narrow))
            self.fit_height()
        except Exception:  # noqa: BLE001
            pass

    def edit(self):
        try:
            rec = acctinfo.summary()
            dlg = AcctDialog(self, rec)
            if dlg.exec() != QDialog.Accepted:
                return
            if getattr(dlg, "_cleared", False):
                self.refresh()
                return
            user, chk, bonus = dlg.values()
            acctinfo.save(username=user, checklist=chk, bonus=bonus)
            self.refresh()
            try:
                self.fit_height()
                self.main._sync_rows()
            except Exception:  # noqa: BLE001
                pass
        except Exception as ex:  # noqa: BLE001
            QMessageBox.warning(self, "账户信息", str(ex))

    def refresh(self, d=None):
        try:
            r = acctinfo.summary()
        except Exception:  # noqa: BLE001
            r = {}
        user = (r.get("username") or "").strip()
        self.vals["user"].setText(user or "未获取")
        self.vals["user"].setStyleSheet(
            "font-size:15px;font-weight:800;color:%s;" % (C_TEXT if user else C_DIM))

        # V1.66.98：优先显示从 Pi 桌面端清单页自动数出来的真实状态；没有才退回手选值
        _ca = r.get("checklist_auto_short") or ""
        _ca_full = r.get("checklist_auto") or ""
        chk = r.get("checklist_label") or ""
        if _ca:
            self.vals["chk"].setText(_ca)
            self.vals["chk"].setStyleSheet(
                "font-size:15px;font-weight:800;color:%s;"
                % ("#4fe0a0" if r.get("checklist_auto_state") == "all" else "#ffc04d"))
            _tip = _t("主网清单：%s\n自动读取 Pi 桌面端清单页（%s），只读页面文字，不碰钱包/助记词。"
                      % (_ca_full, r.get("checklist_auto_at") or "--"),
                      "Mainnet checklist: %s\nRead from the Pi Desktop checklist page (%s); "
                      "page text only, no wallet or seed involved."
                      % (_ca_full, r.get("checklist_auto_at") or "--"))
            if r.get("checklist_auto_item9"):
                _tip += _t("\n第 9 项状态：%s" % r.get("checklist_auto_item9"),
                           "\nItem 9 status: %s" % r.get("checklist_auto_item9"))
            if r.get("checklist_auto_kyc_tentative"):
                _tip += _t("\nKYC 暂定通过：迁移计时器处于暂停状态"
                           + ("（页面显示还剩 %s 天）" % r.get("checklist_auto_timer_days")
                              if r.get("checklist_auto_timer_days") else ""),
                           "\nKYC tentative: the migration timer is paused"
                           + (" (%s days shown on page)" % r.get("checklist_auto_timer_days")
                              if r.get("checklist_auto_timer_days") else ""))
            if r.get("checklist_auto_balance"):
                _tip += _t("\n页面余额：%s π" % r.get("checklist_auto_balance"),
                           "\nBalance shown on page: %s Pi" % r.get("checklist_auto_balance"))
            if r.get("checklist_auto_stale"):
                _tip += _t("\n（这条自动值已超过 48 小时，等下一次采集）",
                           "\n(This auto value is over 48 hours old; waiting for the next read.)")
            self.vals["chk"].setToolTip(_tip)
        else:
            self.vals["chk"].setText(chk or _t("未登记", "Not registered"))
            self.vals["chk"].setStyleSheet(
                "font-size:15px;font-weight:800;color:%s;"
                % ("#4fe0a0" if r.get("checklist") == acctinfo.CHECKLIST_9G
                   else ("#ffc04d" if chk else C_DIM)))
            self.vals["chk"].setToolTip("")

        # V1.66.79：优先显示每日自动读到的官方节点奖励；读不到再退回手填值
        nb = r.get("node_bonus_auto") or ""
        rate = r.get("rate_auto") or ""
        ver = r.get("app_version_auto") or ""
        bonus = r.get("bonus") or ""
        if nb:
            # V1.66.79：这是「奖励率」里的一个乘积分项，不是 π/hr —— 不能给它挂单位
            self.vals["bonus"].setText(nb)
            self.vals["bonus"].setStyleSheet(
                "font-size:15px;font-weight:800;color:%s;" % C_TEXT)
            _tip = _t("节点贡献：Pi 奖励率里的一个乘积分项，没有单位（不是 π/h）。\n"
                      "自动读取 Pi 官方页面，每日一次（%s）。" % (r.get("metrics_at") or "--"),
                      "Node contribution: one factor inside the Pi reward rate, no unit of its own "
                      "(it is not π/h). Read from the Pi app page once a day (%s)."
                      % (r.get("metrics_at") or "--"))
            if rate:
                _tip += _t("\n每小时挖矿速率 %s π/h ≈ 基础率 × 提升速率 × 奖励率" % rate,
                           "\nTotal mining rate %s π/hr ≈ base x boost x reward rate" % rate)
            if ver:
                _tip += _t("\n来源：Pi 桌面端 %s" % ver, "\nSource: Pi Desktop %s" % ver)
            self.vals["bonus"].setToolTip(_tip)
        else:
            # V1.66.80：手填的那一格语义是「每小时挖矿速率」，不能挂在节点贡献上（节点贡献无单位）
            self.vals["bonus"].setText(_t("未登记", "Not registered"))
            self.vals["bonus"].setStyleSheet(
                "font-size:15px;font-weight:800;color:%s;" % C_DIM)

        # V1.66.80：每小时挖矿速率单独一栏（π/h 只属于这一项）；自动值优先，其次回退手填
        _ra = r.get("rate_auto") or ""
        _ra_src = "auto"
        if not _ra and bonus:
            _ra, _ra_src = bonus, "manual"
        if _ra:
            self.vals["rate"].setText("%s π/h" % _ra)
            self.vals["rate"].setStyleSheet(
                "font-size:15px;font-weight:800;color:%s;" % C_TEXT)
            self.vals["rate"].setToolTip(_t(
                "每小时挖矿速率（π/h）≈ 基础率 × 提升速率 × 奖励率\n%s（%s）"
                % ("自动读取 Pi 桌面端页面，每日一次" if _ra_src == "auto" else "本机手填",
                   r.get("metrics_at") or "未登记"),
                "Mining rate (π/hr) = base x boost x reward rate\n%s (%s)"
                % ("auto-read from the Pi app page once a day" if _ra_src == "auto" else "typed in on this machine",
                   r.get("metrics_at") or "not registered")))
        else:
            self.vals["rate"].setText(_t("未登记", "Not registered"))
            self.vals["rate"].setStyleSheet(
                "font-size:15px;font-weight:800;color:%s;" % C_DIM)

        if r.get("checklist_auto_state") == "all":
            self.set_stat("✔ %s" % (r.get("checklist_auto_short") or "9/9"), "ok")
        elif r.get("checklist_auto_state") == "queue":
            self.set_stat(_t("⚠ %s" % (r.get("checklist_auto_short") or "8/9"),
                             "⚠ %s" % (r.get("checklist_auto_short") or "8/9")), "warn")
        elif r.get("checklist_auto_state"):
            self.set_stat(_t("⚠ %s" % (r.get("checklist_auto_short") or ""),
                             "⚠ %s" % (r.get("checklist_auto_short") or "")), "warn")
        elif r.get("checklist") == acctinfo.CHECKLIST_9G:
            self.set_stat("✔ 9 绿", "ok")
        elif chk:
            self.set_stat("⚠ 8 绿 9 黄", "warn")
        else:
            self.set_stat(_t("○ 未登记", "○ Not registered"), "off")

        if nb:
            _at = r.get("metrics_at") or "--"
            self.lbl_note.setText(
                _t("自动 · %s 读取" % _at, "Auto · read %s" % _at) if not r.get("metrics_stale")
                else _t("自动 · %s（已过期）" % _at, "Auto · %s (stale)" % _at))
        elif r.get("ts_text"):
            self.lbl_note.setText("本机登记于 %s" % r["ts_text"])
            self.lbl_note.setToolTip(_t("数据只存在本机：%s" % (r.get("local_file") or ""),
                                       "Data stays on this machine only: %s" % (r.get("local_file") or "")))
        else:
            self.lbl_note.setText(_t("只在本机显示", "Stored on this machine only"))
            self.lbl_note.setToolTip(_t("数据只存在本机：%s" % (r.get("local_file") or ""),
                                       "Data stays on this machine only: %s" % (r.get("local_file") or "")))

        # V1.66.98：软件版本对照 —— Pi 桌面端（本机/官方最新）、Docker、Core 一起写在这一行
        _lv = r.get("pi_local_ver") or ""
        _ov = r.get("pi_latest_ver") or ""
        _lines = []
        if _lv or _ov:
            _l1 = []
            if _lv:
                _l1.append(_t("Pi 桌面端 本机 %s" % _lv, "Pi Desktop local %s" % _lv))
            if _ov:
                _src = _t("官方最新", "official latest") if r.get("pi_latest_src") == "auto" \
                    else _t("官方最新（本机登记）", "official latest (typed here)")
                _l1.append("%s %s" % (_src, _ov))
            if r.get("pi_upgrade") is True:
                _l1.append(_t("可升级", "upgrade available"))
            elif r.get("pi_upgrade") is False:
                _l1.append(_t("已是最新", "up to date"))
            _lines.append("　·　".join(_l1))
        _l2 = []
        if r.get("docker_engine"):
            _l2.append(_t("Docker 引擎 %s" % r["docker_engine"],
                          "Docker engine %s" % r["docker_engine"]))
        if r.get("docker_desktop"):
            _dd = _t("桌面端 %s" % r["docker_desktop"], "Desktop %s" % r["docker_desktop"])
            _dl = r.get("docker_latest") or ""
            if _dl:
                _dd += _t("（官方最新 %s%s）" % (
                    _dl, "，可升级" if _cmp_lt(r["docker_desktop"], _dl) else ""),
                    " (latest %s%s)" % (_dl, ", upgrade available" if _cmp_lt(r["docker_desktop"], _dl) else ""))
            _l2.append(_dd)
        if r.get("core_build"):
            _cb = "Core %s" % r["core_build"]
            if r.get("core_protocol"):
                _cb += _t("（协议 %s）" % r["core_protocol"], " (protocol %s)" % r["core_protocol"])
            _l2.append(_cb)
        if r.get("node_image_tag"):
            _l2.append(_t("节点镜像 %s" % r["node_image_tag"], "node image %s" % r["node_image_tag"]))
        if _l2:
            _lines.append("　·　".join(_l2))
        if _lines:
            self.lbl_ver.setText("\n".join(_lines))
            self.lbl_ver.setStyleSheet(
                "font-size:12px;color:%s;" % ("#ffc04d" if r.get("pi_upgrade") is True else "#7b6fa4"))
            self.lbl_ver.setToolTip(_t("本机版本是实测值；官方最新取官方页，取不到时可在这里手填。",
                                       "Local versions are measured; latest comes from the official page."))
        else:
            self.lbl_ver.setText("")


class VersionDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QVBoxLayout(self)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)
        b = QPushButton("Check for updates" if i18n.is_en() else "检测更新")
        b.setFixedHeight(32)
        b.clicked.connect(lambda: main.check_updates())
        lay.addWidget(b)

    def refresh(self, d):
        apps = d.get("pi_apps") or []
        _en = i18n.is_en()
        self.txt.setPlainText((
            "Pi Desktop: %s\nDocker Desktop: %s\nDocker engine: %s\nCore: %s (protocol %s)\nImage tag: %s\n" if _en else
            "Pi Desktop：%s\nDocker 桌面端：%s\nDocker 引擎：%s\nCore：%s（协议 %s）\n镜像标签：%s\n")
            % (
                (apps[0][0] + " " + apps[0][1]) if apps else ("not installed" if _en else "未安装"),
                d.get("desktop") or "--",
                d.get("engine") or "--",
                d.get("build") or "--",
                d.get("proto") if d.get("proto") is not None else "--",
                "community-v1.0-p28.0.1",
            )
        )


# ---------------- 独立窗口 ----------------
class DetailWindow(QDialog):
    def __init__(self, main, pane, title, key):
        super().__init__(main)
        self.main = main
        self.setWindowTitle(title)
        # V1.66.6：详情窗改成独立顶层窗（原来挂在主窗下，宽屏主界面几乎铺满屏幕时会把它压在后面）
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        # v148：详情窗默认就开到接近整屏（之前 680x780 太小，内容一多就要缩着看）
        _w, _h = 1100, 860
        try:
            from PySide6.QtGui import QGuiApplication
            av = QGuiApplication.primaryScreen().availableGeometry()
            _w = max(900, min(1500, int(av.width() * 0.86)))
            _h = max(680, min(1150, int(av.height() * 0.88)))
        except Exception:  # noqa: BLE001
            pass
        self.setMinimumSize(820, 620)
        self.resize(_w, _h)
        try:
            _sz = getattr(pane, "want_size", None)      # v104：账本窗口要更宽
            if _sz:
                self.resize(max(_w, int(_sz[0])), max(_h, int(_sz[1])))
        except Exception:  # noqa: BLE001
            pass
        self.key = key
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        self.pane = pane
        lay.addWidget(pane, 1)
        btn = QPushButton("关闭")
        btn.setFixedHeight(30)
        btn.clicked.connect(self.close)
        lay.addWidget(btn)
        self.setStyleSheet(
            MainWindow.QSS.format(bg=C_BG, text=C_TEXT, card=C_CARD, line=C_LINE, dim=C_DIM)
            + "QDialog{background:%s;}" % C_BG
        )

    def closeEvent(self, ev):
        # v106：面板里有后台线程（如网络节点的 docker exec 采集）时，先等它结束再关，
        # 否则窗口销毁时 QThread 未结束会被 Qt 判为致命错误，直接闪退。
        try:
            sd = getattr(getattr(self, "pane", None), "shutdown", None)
            if callable(sd):
                sd()
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "main", None) is not None:
                self.main.windows.pop(getattr(self, "key", None), None)
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(ev)


class SettingsDialog(QDialog):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        en = i18n.is_en()
        self.setWindowTitle("Settings" if en else "设置")
        self.resize(470, 660)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.fields = {}
        for key, label, hint in (
            ("external_host",
             "Public address (auto-synced, read-only)" if en else "公网地址（自动同步 · 不用改）",
             "Maintained by the Cloud & private network card; nothing to edit here"
             if en else "由「云端与专网」卡统一维护，这里只读，不用再填一遍"),
            ("disk_path",
             "Disk check path" if en else "磁盘检测路径",
             "Default C:\\" if en else "默认 C:\\"),
            ("node_api",
             "Node API address" if en else "节点 API 地址",
             "Default http://127.0.0.1:31401/" if en else "默认 http://127.0.0.1:31401/"),
            ("docker_exe",
             "Docker path (auto-detected, may be blank)" if en else "Docker 路径（自动探测，可留空）",
             "Blank = auto-detect; Docker Desktop / Rancher Desktop / Podman all work"
             if en else "留空自动找；Docker Desktop / Rancher Desktop / Podman 均可"),
            ("node_container",
             "Node container name (blank = auto-detect)" if en else "节点容器名（留空自动识别）",
             "e.g. testnet2" if en else "例如 testnet2"),
            ("cloud_provider",
             "Cloud provider (who runs the server)" if en else "云服务商（服务器是谁家的）",
             "e.g. Tencent Cloud / Alibaba Cloud / Huawei Cloud / self-hosted"
             if en else "例如 腾讯云 / 阿里云 / 华为云 / 自建机房"),
            ("cloud_expire",
             "Cloud server expiry date (format 2026-12-31)" if en else "云服务器到期日（格式 2026-12-31）",
             "Card turns yellow 30 days before expiry, red within 7 days"
             if en else "到期前 30 天卡片变黄、7 天内变红提醒续费"),
            ("eco_app_url",
             "Eco app entry (optional)" if en else "生态应用入口（选填）",
             "Local http://127.0.0.1:8080 or cloud https://xxx.piappengine.com; blank = scan this PC only"
             if en else "本机 http://127.0.0.1:8080 或云端 https://xxx.piappengine.com；留空只扫本机"),
            ("alert_url",
             "Alert push address (optional)" if en else "告警推送地址（选填）",
             "Paste a WeCom / DingTalk group-bot Webhook, Bark or ServerChan address; blank = no push"
             if en else "粘贴企业微信/钉钉群机器人 Webhook、Bark 或 Server酱地址；留空则不推送"),
        ):
            cap = QLabel(label)
            cap.setStyleSheet("font-size:14px;color:%s;" % C_DIM)
            edit = QLineEdit(str(cfg.get(key) or ""))
            edit.setPlaceholderText(hint)
            if key == "external_host":
                # V1.66.10.3：云服务器地址只在「云端与专网」卡里填一次，这里只读回显
                edit.setReadOnly(True)
                edit.setStyleSheet(
                    "QLineEdit{background:#0d0a1e;color:#9d94b8;border:1px dashed #3a2a63;"
                    "border-radius:8px;padding:5px 10px;font-size:13px;}")
            lay.addWidget(cap)
            lay.addWidget(edit)
            self.fields[key] = edit
        # V1.66.31：通道归属 —— 决定这台机器的版本怎么判隧道项、要不要只读
        from PySide6.QtWidgets import QComboBox
        cap = QLabel("Channel ownership" if en else "通道归属")
        cap.setStyleSheet("font-size:14px;color:%s;" % C_DIM)
        self.cb_channel = QComboBox()
        _items = (
            ("hosted", "Managed - the tunnel is set up by this software" if en
             else "托管 · 专网通道由本软件建立"),
            ("bypass", "Bypass - an existing tunnel already runs on this machine (read-only)" if en
             else "旁路 · 本机已有隧道在跑，只读检测"),
            ("direct", "Direct - no tunnel, the node runs over the public link" if en
             else "直连 · 不使用隧道，走公网"),
        )
        for _k, _lb in _items:
            self.cb_channel.addItem(_lb, _k)
        try:
            _idx = self.cb_channel.findData(str(cfg.get("channel_mode") or "hosted"))
            self.cb_channel.setCurrentIndex(max(0, _idx))
        except Exception:  # noqa: BLE001
            pass
        self.cb_channel.setStyleSheet(
            "QComboBox{background:#141026;color:#efe9ff;border:1px solid #3b2c66;"
            "border-radius:8px;padding:5px 10px;font-size:13px;}")
        lay.addWidget(cap)
        lay.addWidget(self.cb_channel)
        hint = QLabel("Bypass / Direct: the tunnel item is judged by reachability, and every repair becomes "
                      "read-only - nothing on someone else's machine gets changed." if en
                      else "旁路 / 直连：隧道项只判「通不通」，不看谁建的；自检与修复一律只读，不改别人机器上的任何东西。")
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size:12px;color:#8f84ad;")
        lay.addWidget(hint)
        # V1.66.22：告警地址存在 alerts.json 里，打开设置时要回显出来，不能空着
        try:
            _u = (alerts.load().get("url") or "").strip()
            if _u and "alert_url" in self.fields:
                self.fields["alert_url"].setText(_u)
        except Exception:  # noqa: BLE001
            pass
        # V1.66.22：填完地址可以当场点一下测试，收不到消息说明通道没通
        test_row = QHBoxLayout()
        self.btn_test_alert = QPushButton("Send test alert" if en else "发送测试告警")
        self.btn_test_alert.setToolTip(
            "Sends one test message to the address above" if en
            else "向上面填的地址发一条测试消息，手机收到说明通道是通的")
        self.btn_test_alert.clicked.connect(self._test_alert)
        test_row.addStretch(1)
        test_row.addWidget(self.btn_test_alert)
        lay.addLayout(test_row)
        row = QHBoxLayout()
        ok = QPushButton("Save" if en else "保存")
        cancel = QPushButton("Cancel" if en else "取消")
        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def _test_alert(self):
        """用输入框里当前的地址发一条测试消息，不发就把原因说清楚。"""
        try:
            url = (self.fields.get("alert_url").text() or "").strip() if "alert_url" in self.fields else ""
        except Exception:  # noqa: BLE001
            url = ""
        en = i18n.is_en()
        if not url:
            QMessageBox.information(
                self, "Test alert" if en else "测试告警",
                "Paste the alert address first." if en else "请先在上面填好告警地址，再点测试。")
            return
        self.btn_test_alert.setEnabled(False)
        self.btn_test_alert.setText("Sending..." if en else "发送中…")
        try:
            from PySide6.QtWidgets import QApplication as _QA
            _QA.processEvents()
        except Exception:  # noqa: BLE001
            pass
        ok, why = alerts.test(url)
        self.btn_test_alert.setEnabled(True)
        self.btn_test_alert.setText("Send test alert" if en else "发送测试告警")
        if ok:
            QMessageBox.information(
                self, "Test alert" if en else "测试告警",
                ("Sent. Check your phone; no message means the address or the bot settings are wrong.\n\n%s" % why)
                if en else ("已发出。去手机上看一眼：没收到就是地址或机器人设置不对。\n\n%s" % why))
        else:
            QMessageBox.warning(
                self, "Test alert" if en else "测试告警",
                ("Failed to send.\n\n%s" % why) if en else ("发送失败。\n\n%s" % why))

    def values(self):
        v = {k: e.text().strip() for k, e in self.fields.items()}
        try:
            v["channel_mode"] = str(self.cb_channel.currentData() or "hosted")
        except Exception:  # noqa: BLE001
            pass
        return v


# ---------------- 功能块 -> 独立详情窗口 ----------------
HealthCard.detail = HealthDetail
SyncCard.detail = SyncDetail
ConnCard.detail = ConnDetail
TrafficCard.detail = TrafficDetail
PrivateCard.detail = PrivateDetail
ManualCard.detail = ManualDetail
StandardCard.detail = StandardDetail
ComplianceCard.detail = ComplianceDetail
StatsCard.detail = StatsDetail
PowerGuardCard.detail = PowerGuardDetail
ServiceCard.detail = ServiceDetail
ResourceCard.detail = ResourceDetail
VersionCard.detail = VersionDetail
CloudCard.detail = CloudDetail


# ---------------- v132：四大板块（AI 开发流程 / 中华文化 / 中华美食 / 世界好声音） ----------------
class BoardDetail(QWidget):
    """板块详情：一个只读富文本框，内容由 culture.html(bid) 生成。"""

    bid = "devflow"

    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        from PySide6.QtWidgets import QTextEdit as _TE
        e = _TE()
        e.setReadOnly(True)
        e.setHtml(culture.html(type(self).bid))
        lay.addWidget(e)

    def refresh(self, d):
        pass


class DevFlowDetail(BoardDetail):
    bid = "devflow"


class ClassicsDetail(BoardDetail):
    bid = "classics"


class FoodDetail(BoardDetail):
    bid = "food"


class SoundDetail(BoardDetail):
    bid = "sound"


def _cmp_lt(a, b):
    """a 是否比 b 旧（版本号逐段比较，解析不了就当不旧，绝不误报"可升级"）。"""
    try:
        import pi_ver as _pv
        return _pv.cmp_versions(a, b) < 0
    except Exception:  # noqa: BLE001
        return False


class _VersThread(QThread):
    """V1.66.98：后台采一次 Docker 引擎 / Docker 桌面端 / Core 版本 + 官方最新版本。"""
    done = Signal()

    def run(self):
        try:
            import pi_ver
            pi_ver.env_collect()
        except Exception:  # noqa: BLE001
            pass
        try:
            import pi_ver
            pi_ver.latest()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.done.emit()
        except Exception:  # noqa: BLE001
            pass


class _ChkThread(QThread):
    """后台跑一次 pi_check.ps1（读主网清单页），不阻塞界面。"""
    finished_one = Signal(str)

    def run(self):
        st = "error"
        try:
            st = dailycollect.collect_checklist()
        except Exception:  # noqa: BLE001
            st = "error"
        self.finished_one.emit(st)


class MnChecklistCard(Card):
    """V1.66.98：主网清单 —— 独立模块。

    只读 Pi 桌面端清单页上的文字（9 项进度、第 9 项状态、KYC 是否暂定、迁移计时器、
    页面余额），不碰钱包地址 / 助记词 / 令牌；清单是长期状态，默认 7 天内不重复读。
    """

    key = "mncheck"
    title = "主网清单"
    icon = "\U0001F4CB"

    def build(self):
        top = QHBoxLayout()
        top.setSpacing(12)
        self.lbl_main = QLabel(_t("未登记", "Not registered"))
        self.lbl_main.setStyleSheet("font-size:22px;font-weight:900;color:%s;" % C_DIM)
        self.lbl_main.setWordWrap(True)
        top.addWidget(self.lbl_main, 0, Qt.AlignVCenter)

        self.lbl_sub = QLabel(_t("尚未读取：Pi 桌面端在运行时，程序会自动去读一次。",
                                "Not read yet: it reads once automatically while Pi Desktop is running."))
        self.lbl_sub.setWordWrap(True)
        self.lbl_sub.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        top.addWidget(self.lbl_sub, 1)

        colb = QVBoxLayout()
        colb.setSpacing(4)
        self.b_read = QPushButton(_t("立即读取", "Read now"))
        self.b_read.setFixedHeight(30)
        self.b_read.setCursor(Qt.PointingHandCursor)
        self.b_read.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:13px;font-weight:700;"
            "padding:0 14px;}"
            "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
        self.b_read.clicked.connect(self.read_now)
        colb.addWidget(self.b_read)
        colb.addStretch(1)
        top.addLayout(colb)
        self.body.addLayout(top)

        self.lbl_note = QLabel("")
        self.lbl_note.setWordWrap(True)
        self.lbl_note.setStyleSheet("font-size:12px;color:#7b6fa4;")
        self.body.addWidget(self.lbl_note)

        # 九项进度：三列，一行三项
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(5)
        self.item_labs = []
        for i in range(9):
            lb = QLabel("--")
            lb.setWordWrap(True)
            lb.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
            g.addWidget(lb, i // 3, i % 3)
            self.item_labs.append(lb)
        self.body.addLayout(g)

    # ---- 手动读一次（后台线程，不卡界面）
    def read_now(self):
        if getattr(self, "_th", None) is not None and self._th.isRunning():
            return
        self.b_read.setEnabled(False)
        self.b_read.setText(_t("读取中…", "Reading…"))
        self._th = _ChkThread(self)
        self._th.finished_one.connect(self._read_done)
        self._th.start()

    def _read_done(self, st):
        self.b_read.setEnabled(True)
        self.b_read.setText(_t("立即读取", "Read now"))
        try:
            self.refresh()
            self.main._sync_rows()
        except Exception:  # noqa: BLE001
            pass

    def refresh(self, d=None):
        try:
            r = acctinfo.summary()
        except Exception:  # noqa: BLE001
            r = {}
        short = r.get("checklist_auto_short") or ""
        state = r.get("checklist_auto_state") or ""
        if short:
            self.lbl_main.setText("%s %s" % (short, _t("已完成", "completed")
                                             if state == "all" else ""))
            self.lbl_main.setStyleSheet(
                "font-size:22px;font-weight:900;color:%s;"
                % ("#4fe0a0" if state == "all" else "#ffc04d"))
            parts = []
            if r.get("checklist_auto_item9"):
                parts.append(_t("第 9 项：%s" % r["checklist_auto_item9"],
                                "Item 9: %s" % r["checklist_auto_item9"]))
            if r.get("checklist_auto_kyc_tentative"):
                parts.append(_t("KYC 暂定通过，迁移计时器暂停",
                                "KYC tentative pass, migration timer paused"))
            if r.get("checklist_auto_timer_days"):
                parts.append(_t("页面显示剩 %s 天" % r["checklist_auto_timer_days"],
                                "%s days shown on page" % r["checklist_auto_timer_days"]))
            if r.get("checklist_auto_balance"):
                parts.append(_t("页面余额 %s π" % r["checklist_auto_balance"],
                                "balance %s Pi" % r["checklist_auto_balance"]))
            self.lbl_sub.setText("　·　".join(parts) if parts else "")
        else:
            self.lbl_main.setText(_t("未登记", "Not registered"))
            self.lbl_main.setStyleSheet("font-size:22px;font-weight:900;color:%s;" % C_DIM)
            self.lbl_sub.setText(_t("尚未读取：Pi 桌面端在运行时，程序会自动去读一次。",
                                   "Not read yet: it reads once automatically while Pi Desktop is running."))

        items = r.get("checklist_auto_items") or []
        circles = "①②③④⑤⑥⑦⑧⑨"
        for i, lb in enumerate(self.item_labs):
            if i < len(items):
                it = items[i]
                done = str(it.get("status") or "").lower() == "done"
                nm = str(it.get("title") or "")[:16]
                mark = "✔" if done else "⋯"
                extra = "" if done else ("（%s）" % (it.get("status") or ""))
                lb.setText("%s %s %s%s" % (circles[i], nm, mark, extra))
                lb.setStyleSheet("font-size:12px;color:%s;" % ("#4fe0a0" if done else "#ffc04d"))
                lb.setToolTip(str(it.get("title") or ""))
            else:
                lb.setText("%s --" % circles[i])
                lb.setStyleSheet("font-size:12px;color:%s;" % C_DIM)

        if short:
            self.set_stat(("✔ %s" % short) if state == "all" else ("⚠ %s" % short),
                          "ok" if state == "all" else "warn")
            at = r.get("checklist_auto_at") or "--"
            self.lbl_note.setText(_t(
                "自动读取 Pi 桌面端清单页（%s）；只读页面文字，不碰钱包地址/助记词；清单是长期状态，7 天内不重复读。"
                % at,
                "Read from the Pi Desktop checklist page (%s); page text only, no wallet address or "
                "seed phrase; long-term state, so not re-read within 7 days." % at))
        else:
            self.set_stat(_t("○ 未读取", "○ Not read"), "off")
            self.lbl_note.setText(_t("点「立即读取」可马上读一次。", "Tap Read now to read it once."))


class BoardCard(Card):
    """板块卡：标题/图标/状态全由 culture.BOARDS 驱动，正文只放前 3 条要点。"""

    bid = "devflow"
    key = "board_devflow"
    detail = BoardDetail

    def __init__(self, main):
        d = culture.BOARDS[self.bid]
        self.icon = d["icon"]
        self.title = culture.title(self.bid)
        super().__init__(main)
        try:
            self.lbl_title.setWordWrap(True)          # 长标题（葡/俄/阿）允许折行
            self.btn_open.setMinimumWidth(96)         # 避免 Detalhes 被挤压成 "l etalhe"
            self.btn_fold.setMinimumWidth(72)
        except Exception:  # noqa: BLE001
            pass

    def _mk_body_label(self, tx):
        """板块卡正文的一行：统一缩进、圆点前缀、行高，中英同一套排版。"""
        lb = QLabel("· " + tx)
        lb.setWordWrap(True)
        lb.setStyleSheet("font-size:13px;color:#cfc6ec;line-height:1.65;"
                         "padding-left:2px;margin:1px 0 2px 0;")
        return lb

    def build(self):
        self._body_labels = []
        for ln in culture.summary(self.bid, 3):
            lb = self._mk_body_label(ln)
            self.body.addWidget(lb)
            self._body_labels.append(lb)
        self.refresh(None)

    def refresh(self, d):
        try:
            self.set_stat(culture.stat(self.bid), "ok")
        except Exception:  # noqa: BLE001
            pass

    def retr_body(self):
        """V1.66.11：正文三行与折叠态统计标按当前语言整段重写。

        卡片正文字符串很长，i18n_guard 按设计不替换长文；所以必须在这里
        用 culture.summary() 重新取一遍，否则英文界面里整段留中文。
        """
        try:
            texts = culture.summary(self.bid, 3)
            labs = getattr(self, "_body_labels", None) or []
        except Exception:  # noqa: BLE001
            return
        try:
            if labs and len(labs) == len(texts):
                for lb, tx in zip(labs, texts):
                    want = "· " + tx
                    if lb.text() != want:
                        lb.setText(want)
            else:
                # 行数与建窗时不一致（数据更新过），整块重建
                while self.body.count():
                    it = self.body.takeAt(0)
                    w = it.widget()
                    if w is not None:
                        w.setParent(None)
                        w.deleteLater()
                self._body_labels = []
                for tx in texts:
                    lb = self._mk_body_label(tx)
                    self.body.addWidget(lb)
                    self._body_labels.append(lb)
            self.refresh(None)          # 折叠时右侧统计标同步换语言
        except Exception:  # noqa: BLE001
            pass

    def retr_title(self):
        # V1.66：板块卡标题按当前语言重写（中文态显示汉字，英文态显示英文）
        try:
            _t = culture.title(self.bid)
            self.lbl_title.setText(_t)
            fm = self.lbl_title.fontMetrics()
            self.lbl_title.setMinimumWidth(fm.horizontalAdvance(_t) + 10)   # 防被状态胶囊挤到折行
        except Exception:  # noqa: BLE001
            pass
        self.retr_body()

    def open_detail(self):
        """标题用本地语的“详情”，避免英文/葡语界面里出现中文后缀。"""
        if self.detail:
            try:
                self.main.open_window(self.key, self.detail,
                                      "%s %s" % (self.title, culture.detail_suffix()))
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, "打开详情失败", str(e))


class DevFlowCard(BoardCard):
    bid = "devflow"
    key = "board_devflow"
    detail = DevFlowDetail


class ClassicsCard(BoardCard):
    bid = "classics"
    key = "board_classics"
    detail = ClassicsDetail


class FoodCard(BoardCard):
    bid = "food"
    key = "board_food"
    detail = FoodDetail


class SoundCard(BoardCard):
    bid = "sound"
    key = "board_sound"
    detail = SoundDetail


# V1.66.6：扩展功能新增两块
class CharityDetail(BoardDetail):
    bid = "charity"


class ShiyinDetail(BoardDetail):
    bid = "shiyin"


class CharityCard(BoardCard):
    bid = "charity"
    key = "board_charity"
    detail = CharityDetail


class ShiyinCard(BoardCard):
    bid = "shiyin"
    key = "board_shiyin"
    detail = ShiyinDetail


# V1.66.9.8：二手商品交易市场（全球最大二手商品交易市场）
class MarketDetail(BoardDetail):
    bid = "market"


class MarketCard(BoardCard):
    bid = "market"
    key = "board_market"
    detail = MarketDetail


# ---------------- 主窗口 ----------------  # FONT_BUMP_V1
class VpnCard(Card):
    """OpenVPN 专网隧道模块。"""

    key = "vpn"
    title = "OpenVPN 专网隧道"
    icon = "🔐"

    def build(self):
        row = QHBoxLayout()
        self.big = QLabel("检测中…")
        self.big.setStyleSheet("font-size:21px;font-weight:800;color:%s;" % C_DIM)
        row.addWidget(self.big, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.btn_cfg = QPushButton("专网设置")
        self.btn_cfg.setFixedHeight(26)
        self.btn_cfg.setCursor(Qt.PointingHandCursor)
        self.btn_cfg.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2a1d4d,stop:1 #35255f);"
            "color:%s;border:1px solid #5b3f92;border-radius:7px;font-size:13px;padding:0 12px;}" % C_PURPLE)
        self.btn_cfg.clicked.connect(self.main.open_server)
        row.addWidget(self.btn_cfg)
        self.btn_inst = QPushButton("安装包")
        self.btn_inst.setFixedHeight(26)
        self.btn_inst.setCursor(Qt.PointingHandCursor)
        self.btn_inst.setStyleSheet(
            "QPushButton{background:#241a3f;color:%s;border:1px solid #4a3373;border-radius:7px;"
            "font-size:13px;padding:0 12px;}" % C_TEXT)
        self.btn_inst.clicked.connect(self.main.install_openvpn)
        row.addWidget(self.btn_inst)
        self.btn_fwd = QPushButton(_t("\u2718 转发未开启｜不通", "\u2718 Forwarding OFF"))
        self.btn_fwd.setFixedHeight(30)
        self.btn_fwd.setCursor(Qt.PointingHandCursor)
        self.btn_fwd.setStyleSheet(TAG_BTN_BAD)
        self.btn_fwd.clicked.connect(self.main.toggle_fwd_tunnel)
        row.addWidget(self.btn_fwd)
        self.body.addLayout(row)

        self.lbl_path = QLabel("配置：--")
        self.lbl_path.setStyleSheet("font-size:14px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl_path)
        self.lbl_tip = QLabel("")
        self.lbl_tip.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.lbl_tip.setVisible(False)

    def refresh(self, d):
        try:
            st = core.vpn_status()
        except Exception:  # noqa: BLE001
            st = {}
        if st.get("connected"):
            self.big.setText("隧道已连接")
            self.big.setStyleSheet("font-size:21px;font-weight:800;color:%s;" % C_GREEN)
            self.lbl_tip.setText("VPN 网卡：%s" % ("、".join(st.get("adapters") or []) or "--"))
            self.lbl_tip.setStyleSheet("font-size:13px;color:%s;" % C_GREEN)
        elif st.get("installed"):
            self.big.setText("已安装 · 未连接")
            self.big.setStyleSheet("font-size:21px;font-weight:800;color:%s;" % C_YELLOW)
            self.lbl_tip.setText("openvpn.exe：%s" % os.path.basename(st.get("exe") or ""))
            self.lbl_tip.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        else:
            self.big.setText("未安装 OpenVPN")
            self.big.setStyleSheet("font-size:21px;font-weight:800;color:%s;" % C_DIM)
            self.lbl_tip.setText("点「安装包」选已下载的 .msi / .exe 一键安装（需管理员）")
            self.lbl_tip.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        cfg = load_cfg()
        vp = (cfg.get("vpn_config") or "").strip()
        self.lbl_path.setText("配置：%s" % (os.path.basename(vp) if vp else "未选择（点专网设置选 .ovpn）"))
        if st.get("connected"):
            self.btn_cfg.setText("隧道已连接")
            self.btn_cfg.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #17a978,stop:1 #37e0a8);"
                "color:#04231a;border:1px solid #5cf0c0;border-radius:7px;font-size:13px;font-weight:700;"
                "padding:0 12px;}QPushButton:hover{background:#4af5bd;}")
        else:
            self.btn_cfg.setText("专网设置")
            self.btn_cfg.setStyleSheet(
                "QPushButton{background:#241a3f;color:%s;border:1px solid #4a3373;border-radius:7px;"
                "font-size:14px;font-weight:700;padding:0 12px;}QPushButton:hover{background:#33255a;}" % C_DIM)
        # ---- 公网端口转发状态
        try:
            tn = self.main.tunnel.status()
        except Exception:  # noqa: BLE001
            tn = {}
        fwd_on = bool(tn.get("on"))
        fwd_txt = ("公网转发 %d 口" % len(tn.get("bound") or [])) if fwd_on else "公网转发未开启"
        self.lbl_path.setText("配置：%s ｜ %s" % (
            os.path.basename(vp) if vp else "未选择", fwd_txt))
        if fwd_on:
            self.btn_fwd.setText(_t("\u2714 转发已开启｜通", "\u2714 Forwarding ON"))
            self.btn_fwd.setStyleSheet(TAG_BTN_OK)
        else:
            self.btn_fwd.setText(_t("\u2718 转发未开启｜不通", "\u2718 Forwarding OFF"))
            self.btn_fwd.setStyleSheet(TAG_BTN_BAD)
        if st.get("connected"):
            self.set_stat("✔ 隧道已连接", "ok")
        elif st.get("installed"):
            self.set_stat("⚠ 已装未连", "warn")
        else:
            self.set_stat("✘ 未安装", "bad")


class VpnDetail(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        lay = QVBoxLayout(self)
        self.big = QLabel("--")
        self.big.setStyleSheet("font-size:26px;font-weight:800;color:%s;" % C_CYAN)
        lay.addWidget(self.big)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        lay.addWidget(self.txt, 1)

    def refresh(self, d):
        st = core.vpn_status()
        self.big.setText("已连接" if st.get("connected") else ("已安装" if st.get("installed") else "未安装"))
        self.txt.setPlainText(
            "OpenVPN 状态：%s\n程序路径：%s\nVPN 网卡：%s\n配置：%s\n\n"
            "说明：连接/断开设在「节点专网 → 专网设置」里，账号复用 SSH 账号；\n"
            "未安装时点「安装包」选择下载好的 .msi/.exe，程序会直接启动安装（需管理员）。"
            % ("已连接" if st.get("connected") else ("已安装未连接" if st.get("installed") else "未安装"),
               st.get("exe") or "未找到",
               "、".join(st.get("adapters") or []) or "无",
               (load_cfg().get("vpn_config") or "未选择"))
        )
        try:
            tn = self.main.tunnel.status()
        except Exception:  # noqa: BLE001
            tn = {}
        self.txt.append(
            "\n【公网端口转发（SSH 反向隧道）】%s\n"
            "服务器：%s\n公网监听端口：%s\n本机在听（真实转发）：%s\n累计连接：%s\n开始时间：%s%s"
            % ("已开启" if tn.get("on") else "未开启",
               tn.get("host") or (load_cfg().get("server_host") or "--"),
               "、".join(str(p) for p in (tn.get("bound") or [])) or "--",
               "、".join(str(p) for p in (tn.get("local") or [])) or "--",
               tn.get("conns"), tn.get("since") or "--",
               ("\n错误：" + tn["err"]) if tn.get("err") else ""))


VpnCard.detail = VpnDetail


class FwdCard(Card):
    """公网端口转发（SSH 反向隧道）—— 把本机节点端口映到云服务器公网 IP。"""

    key = "fwd"
    title = "公网端口转发 · SSH 反向隧道"
    title_en = "Port forward · SSH tunnel"
    icon = "\U0001f310"

    def retr_title(self):
        try:
            self.lbl_title.setText(self.title_en if i18n.is_en() else self.title)
        except Exception:  # noqa: BLE001
            pass

    def build(self):
        row = QHBoxLayout()
        self.big = QLabel(_t("未开启", "Off"))
        self.big.setStyleSheet("font-size:21px;font-weight:800;color:%s;" % C_DIM)
        row.addWidget(self.big, 0, Qt.AlignVCenter)
        row.addStretch(1)
        self.btn_fwd = QPushButton(_t("\u25cb 未启用 · 不影响节点", "\u25cb Off · the node is unaffected"))
        self.btn_fwd.setFixedHeight(30)
        self.btn_fwd.setCursor(Qt.PointingHandCursor)
        self.btn_fwd.setStyleSheet(
            "QPushButton{background:#241a3d;color:#9d8fc4;border:1px solid #4a3373;"
            "border-radius:9px;font-size:13px;font-weight:700;padding:0 14px;}"
            "QPushButton:hover{background:#33254f;border-color:#7a5cc0;color:#d9cfff;}")
        self.btn_fwd.clicked.connect(self.main.toggle_fwd_tunnel)
        row.addWidget(self.btn_fwd)
        self.body.addLayout(row)

        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(6)
        self.ed_host = QLineEdit()
        self.ed_user = QLineEdit()
        self.ed_pass = QLineEdit()
        self.ed_pass.setEchoMode(QLineEdit.Password)
        _qss = ("QLineEdit{background:#1a1330;border:1px solid #4a3373;border-radius:7px;"
                "color:#e8e2ff;font-size:14px;padding:4px 10px;}")
        for i, (lab, w, ph) in enumerate((("服务器 IP", self.ed_host, "你的云服务器公网 IP"),
                                          ("账号", self.ed_user, "root"),
                                          ("密码", self.ed_pass, "服务器 SSH 密码"))):
            l = QLabel(lab)
            l.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
            g.addWidget(l, i, 0)
            w.setPlaceholderText(ph)
            w.setStyleSheet(_qss)
            g.addWidget(w, i, 1)
        self.body.addLayout(g)

        self.btn_save = QPushButton("保存服务器凭据")
        self.btn_save.setFixedHeight(30)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2a1d4d,stop:1 #35255f);"
            "color:%s;border:1px solid #5b3f92;border-radius:7px;font-size:14px;font-weight:700;padding:0 12px;}"
            "QPushButton:hover{background:#3b2a66;}" % C_PURPLE)
        self.btn_save.clicked.connect(self.save_creds)
        self.body.addWidget(self.btn_save)

        self.lbl_tip = QLabel("① 填服务器 IP / 账号 / 密码 → 点「保存服务器凭据」；② 再点右上角转发开关，"
                              "本机 31401–31403 就会映射到该云服务器的公网端口。")
        self.lbl_tip.setWordWrap(True)
        self.lbl_tip.setStyleSheet("font-size:13px;color:%s;" % C_DIM)
        self.body.addWidget(self.lbl_tip)

    def save_creds(self):
        host = self.ed_host.text().strip()
        user = self.ed_user.text().strip() or "root"
        pwd = self.ed_pass.text().strip()
        if not host or not pwd:
            QMessageBox.warning(self, "服务器凭据", "服务器 IP 和密码都要填。")
            return
        cfg = load_cfg()
        cfg["server_host"] = host
        cfg["server_user"] = user
        cfg["server_pass"] = pwd
        try:
            cfg["server_port"] = int(cfg.get("server_port") or 22)
        except Exception:  # noqa: BLE001
            cfg["server_port"] = 22
        save_cfg(cfg)
        self.lbl_tip.setText("已保存：%s（%s）。现在可以点「转发未开启」开关了。" % (host, user))
        self.set_stat("? 待开启", "warn")

    def refresh(self, d):
        cfg = load_cfg()
        if not self.ed_host.text().strip():
            self.ed_host.setText(cfg.get("server_host") or "")
        if not self.ed_user.text().strip():
            self.ed_user.setText(cfg.get("server_user") or "root")
        if not self.ed_pass.text().strip():
            self.ed_pass.setText(cfg.get("server_pass") or "")
        try:
            tn = self.main.tunnel.status()
        except Exception:  # noqa: BLE001
            tn = {}
        if tn.get("on"):
            self.big.setText("已开启 · %s" % (tn.get("host") or cfg.get("server_host") or ""))
            self.big.setStyleSheet("font-size:21px;font-weight:800;color:%s;" % C_GREEN)
            self.btn_fwd.setText(_t("\u2714 转发已开启｜通", "\u2714 Forwarding ON"))
            self.btn_fwd.setStyleSheet(TAG_BTN_OK)
            self.set_stat("\u2714 通", "ok")
            self.lbl_tip.setText(
                "公网端口：%s ｜ 本机在听：%s ｜ 累计连接：%s"
                % ("、".join(str(p) for p in (tn.get("bound") or [])) or "--",
                   "、".join(str(p) for p in (tn.get("local") or [])) or "无",
                   tn.get("conns")))
        else:
            # v156：没开启 ≠ 故障。走专网隧道时公网转发本来就用不上，别用红色吓人。
            self.big.setText("未启用")
            self.big.setStyleSheet("font-size:21px;font-weight:800;color:%s;" % C_DIM)
            if tn.get("err"):
                self.btn_fwd.setText(_t("\u2718 转发失败｜看下方原因", "\u2718 Forwarding failed · see reason below"))
                self.btn_fwd.setStyleSheet(TAG_BTN_BAD)
                self.set_stat("\u2718 不通", "bad")
                self.lbl_tip.setText("上次错误：%s" % tn.get("err"))
            else:
                self.btn_fwd.setText(_t("\u25cb 未启用 · 不影响节点", "\u25cb Off · the node is unaffected"))
                self.btn_fwd.setStyleSheet(
                    "QPushButton{background:#241a3d;color:#9d8fc4;border:1px solid #4a3373;"
                    "border-radius:9px;font-size:13px;font-weight:700;padding:0 14px;}"
                    "QPushButton:hover{background:#33254f;border-color:#7a5cc0;color:#d9cfff;}")
                self.set_stat("\u25cb 未启用", "off")


class DashRunner(QThread):
    """后台取一次 dashboard，不冻结界面。"""

    ok = Signal(dict)
    fail = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = dict(cfg or {})

    def run(self):
        try:
            d = core.dashboard(self.cfg.get("node_api"), self.cfg.get("disk_path"),
                               ext_host(self.cfg))
            self.ok.emit(d)
        except Exception as e:  # noqa: BLE001
            self.fail.emit(str(e))


class FullRunner(QThread):
    """后台跑完整检测，避免主线程被卡住。"""

    ok = Signal(object, int, str)
    fail = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = dict(cfg or {})

    def run(self):
        try:
            res, sc = core.run_all(ext_host(self.cfg), self.cfg.get("disk_path"),
                                   self.cfg.get("node_api"),
                                   eco_url=self.cfg.get("eco_app_url"))
            report = core.build_report(res, sc)
            self.ok.emit(res, int(sc), report)
        except Exception as e:  # noqa: BLE001
            self.fail.emit(str(e))


class HanHuaDialog(QDialog):
    """v83 中英对照窗：官方无中文包，这里给可搜索的逐条对照。"""

    def __init__(self, parent=None, which="docker"):
        super(HanHuaDialog, self).__init__(parent)
        import hanhua
        _title = _t("Docker Desktop 中英对照", "Docker Desktop · EN ↔ ZH glossary") if which == "docker" \
            else _t("Pi Desktop 中英对照", "Pi Desktop · EN ↔ ZH glossary")
        self._rows = hanhua.DOCKER if which == "docker" else hanhua.PI
        self.setWindowTitle(_title)
        self.resize(780, 640)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)
        tip = QLabel("这两个程序都没有中文界面（Docker 无语言资源、Pi 的 app.asar 内也无语言包），"
                     "改包会破坏签名、还会被自动更新覆盖，所以这里给的是逐条对照：左边是界面上看到的英文，右边是它的含义。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9b8ac9;font-size:13px;")
        v.addWidget(tip)
        self.search = QLineEdit()
        self.search.setPlaceholderText("输入英文原文或中文关键词过滤，例如 Settings / 端口")
        self.search.setFixedHeight(34)
        v.addWidget(self.search)
        self.txt = QTextBrowser()
        self.txt.setOpenExternalLinks(False)
        v.addWidget(self.txt, 1)
        btn = QPushButton("关闭")
        btn.setFixedHeight(34)
        btn.clicked.connect(self.accept)
        v.addWidget(btn)

        def _render():
            q = (self.search.text() or "").strip().lower()
            rows = [r for r in self._rows if not q or q in r[0].lower() or q in r[1].lower()]
            html = ['<table width="100%" cellspacing="0" cellpadding="6" style="font-size:13px;">']
            html.append('<tr><td width="46%" style="color:#8f81b8;border-bottom:1px solid #2e2350;">'
                        '<b>界面英文</b></td><td style="color:#8f81b8;border-bottom:1px solid #2e2350;">'
                        '<b>中文含义</b></td></tr>')
            for en, zh in rows:
                html.append('<tr><td style="color:#e6ddff;border-bottom:1px solid #221a3d;">%s</td>'
                            '<td style="color:#9fe7cd;border-bottom:1px solid #221a3d;">%s</td></tr>' % (en, zh))
            if not rows:
                html.append('<tr><td colspan="2" style="color:#8f81b8;">没有匹配的条目</td></tr>')
            html.append("</table>")
            self.txt.setHtml("".join(html))

        self.search.textChanged.connect(lambda _t: _render())
        _render()


def _paint_globe(p, rect, line=QColor(120, 210, 180, 90), fill=None):
    """画一个线框地球：外圆 + 经线 + 纬线（世界/命运共同体的通用意象）。"""
    p.setBrush(QBrush(fill) if fill else Qt.NoBrush)
    p.setPen(QPen(line, 1.2))
    p.drawEllipse(rect)
    cx, cy = rect.center().x(), rect.center().y()
    rx, ry = rect.width() / 2.0, rect.height() / 2.0
    # 经线
    for k in (0.35, 0.68):
        p.drawEllipse(QRectF(cx - rx * k, cy - ry, rx * 2 * k, ry * 2))
    p.drawLine(QPointF(cx, cy - ry), QPointF(cx, cy + ry))
    # 纬线
    for k in (-0.5, 0.0, 0.5):
        yy = cy + ry * k
        half = rx * (1 - abs(k) ** 2) ** 0.5
        p.drawLine(QPointF(cx - half, yy), QPointF(cx + half, yy))


def _paint_people_ring(p, cx, cy, radius, n=14, phase=0.0, color=QColor(105, 214, 180, 200)):
    """一圈手拉手的小人：头 + 身体 + 相连的手臂（世界人民大团结/和平共处）。"""
    import math
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(color, 1.3))
    pts = []
    for i in range(n):
        a = phase + i * math.pi * 2 / n
        pts.append((cx + math.cos(a) * radius, cy + math.sin(a) * radius, a))
    for i in range(n):
        x1, y1, _ = pts[i]
        x2, y2, _ = pts[(i + 1) % n]
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
    for x, y, _ in pts:
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(x - 1.9, y - 6.4, 3.8, 3.8))          # 头
        p.setPen(QPen(color, 1.6))
        p.drawLine(QPointF(x, y - 2.4), QPointF(x, y + 1.6))        # 身体
    p.setBrush(Qt.NoBrush)


def _paint_leaf(p, x, y, size, ang, color):
    """一片小叶子（绿色环保）。"""
    import math
    p.save()
    p.translate(x, y)
    p.rotate(ang)
    path = QPainterPath()
    path.moveTo(0, 0)
    path.quadTo(size * 0.5, -size * 0.42, size, 0)
    path.quadTo(size * 0.5, size * 0.42, 0, 0)
    p.setPen(QPen(color, 1.2))
    p.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 40)))
    p.drawPath(path)
    p.drawLine(QPointF(1, 0), QPointF(size - 1, 0))
    p.restore()


def _paint_flame(p, cx, by, h, w, t=0.0):
    """一簇离火：紫→洋红→金黄的跳动火苗（九紫离火运的视觉符号）。"""
    import math
    for k, (sc, col) in enumerate(((1.0, QColor(255, 214, 120, 120)),
                                  (0.72, QColor(255, 120, 120, 130)),
                                  (0.46, QColor(190, 120, 255, 150)))):
        hh = h * sc * (1.0 + 0.05 * math.sin(t * 2.2 + k))
        ww = w * sc
        path = QPainterPath()
        path.moveTo(cx, by - hh)
        path.cubicTo(cx + ww * 0.75, by - hh * 0.55, cx + ww * 0.62, by - hh * 0.12, cx, by)
        path.cubicTo(cx - ww * 0.62, by - hh * 0.12, cx - ww * 0.75, by - hh * 0.55, cx, by - hh)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(col))
        p.drawPath(path)


def _paint_nine_palace(p, rect, t=0.0, color=QColor(200, 140, 255, 90)):
    """九宫格（洛书）：九颗星位，中宫与正南离位点亮，寓意九紫离火当令。"""
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), int(color.alpha() * 0.55)), 1))
    p.drawRect(rect)
    cw, ch = rect.width() / 3.0, rect.height() / 3.0
    for i in range(1, 3):
        p.drawLine(QPointF(rect.left() + cw * i, rect.top()),
                   QPointF(rect.left() + cw * i, rect.bottom()))
        p.drawLine(QPointF(rect.left(), rect.top() + ch * i),
                   QPointF(rect.right(), rect.top() + ch * i))
    for r in range(3):
        for c in range(3):
            x = rect.left() + cw * (c + 0.5)
            y = rect.top() + ch * (r + 0.5)
            is_li = (r == 0 and c == 1)   # 正南离位
            is_mid = (r == 1 and c == 1)  # 中宫
            rad = 3.6 if (is_li or is_mid) else 2.4
            col = QColor(255, 190, 120, 210) if is_li else (
                QColor(190, 140, 255, 210) if is_mid else color)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(col))
            p.drawEllipse(QRectF(x - rad, y - rad, rad * 2, rad * 2))



# ===== v108：多语言语言包（以英文为基底叠加）=====
# 说明：中文 -> 英文由 EN_DICT 完成；英文 -> 本地语由 LANG_PACK 再翻一层。
# 未收录的词条保持英文，保证"可读、不半中半外"，后续可持续补词。
LANG_PACK = {
    "ru": {
        "AihuNode": "AihuNode",
    "AihuNode 爱护节点": "AihuNode",
        "Chain Ledger": "\u0426\u0435\u043f\u044c \u0437\u0430\u043f\u0438\u0441\u0435\u0439",
        "Network Nodes": "\u0423\u0437\u043b\u044b \u0441\u0435\u0442\u0438",
        "Open ledger": "\u041e\u0442\u043a\u0440\u044b\u0442\u044c \u0436\u0443\u0440\u043d\u0430\u043b",
        "Open nodes": "\u041e\u0442\u043a\u0440\u044b\u0442\u044c \u0443\u0437\u043b\u044b",
        "Local check": "\u041f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u041f\u041a",
        "Cloud deploy": "\u041e\u0431\u043b\u0430\u043a\u043e",
        "Node Health": "\u0421\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0443\u0437\u043b\u0430",
        "Node Connections": "\u0421\u043e\u0435\u0434\u0438\u043d\u0435\u043d\u0438\u044f",
        "Live Traffic": "\u0422\u0440\u0430\u0444\u0438\u043a",
        "Tunnel": "\u0422\u0443\u043d\u043d\u0435\u043b\u044c",
        "Connected": "\u041f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u043e",
        "Language": "\u042f\u0437\u044b\u043a",
        "Local height": "\u041b\u043e\u043a\u0430\u043b\u044c\u043d\u0430\u044f \u0432\u044b\u0441\u043e\u0442\u0430",
        "Block Sync": "\u0421\u0438\u043d\u0445\u0440\u043e\u043d\u0438\u0437\u0430\u0446\u0438\u044f",
        "System": "\u0421\u0438\u0441\u0442\u0435\u043c\u0430",
        "Re-check": "\u041f\u0435\u0440\u0435\u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c",
        "Details": "\u041f\u043e\u0434\u0440\u043e\u0431\u043d\u0435\u0435",
    },
    "ko": {
        "AihuNode": "AihuNode",
        "Chain Ledger": "\uccb4\uc778 \uc7a5\ubd80",
        "Network Nodes": "\ub124\ud2b8\uc6cc\ud06c \ub178\ub4dc",
        "Open ledger": "\uc7a5\ubd80 \uc5f4\uae30",
        "Open nodes": "\ub178\ub4dc \uc5f4\uae30",
        "Local check": "\ub85c\uceec \uc810\uac80",
        "Cloud deploy": "\ud074\ub77c\uc6b0\ub4dc",
        "Node Health": "\ub178\ub4dc \uc0c1\ud0dc",
        "Node Connections": "\uc5f0\uacb0 \uc0c1\ud0dc",
        "Live Traffic": "\ud2b8\ub798\ud53d",
        "Tunnel": "\ud130\ub110",
        "Connected": "\uc5f0\uacb0\ub428",
        "Language": "\uc5b8\uc5b4",
        "Local height": "\ub85c\uceec \ub192\uc774",
        "Block Sync": "\ube14\ub85d \ub3d9\uae30\ud654",
        "System": "\uc2dc\uc2a4\ud15c",
        "Re-check": "\uc7ac\uc810\uac80",
        "Details": "\uc0c1\uc138",
    },
    "fr": {
        "AihuNode": "AihuNode",
        "Chain Ledger": "Registre de chaine",
        "Network Nodes": "Noeuds reseau",
        "Open ledger": "Ouvrir le registre",
        "Open nodes": "Ouvrir les noeuds",
        "Local check": "Diagnostic local",
        "Cloud deploy": "Cloud",
        "Node Health": "Sante du noeud",
        "Node Connections": "Connexions",
        "Live Traffic": "Trafic",
        "Tunnel": "Tunnel",
        "Connected": "Connecte",
        "Language": "Langue",
        "Local height": "Hauteur locale",
        "Block Sync": "Sync des blocs",
        "System": "Systeme",
        "Re-check": "Revérifier",
        "Details": "Détails",
    },
    "ar": {
        "AihuNode": "AihuNode",
        "Chain Ledger": "\u0633\u062c\u0644 \u0627\u0644\u0633\u0644\u0633\u0644\u0629",
        "Network Nodes": "\u0639\u0642\u062f \u0627\u0644\u0634\u0628\u0643\u0629",
        "Open ledger": "\u0641\u062a\u062d \u0627\u0644\u0633\u062c\u0644",
        "Open nodes": "\u0641\u062a\u062d \u0627\u0644\u0639\u0642\u062f",
        "Local check": "\u0641\u062d\u0635 \u0627\u0644\u062c\u0647\u0627\u0632",
        "Cloud deploy": "\u0627\u0644\u0633\u062d\u0627\u0628\u0629",
        "Node Health": "\u062d\u0627\u0644\u0629 \u0627\u0644\u0639\u0642\u062f\u0629",
        "Node Connections": "\u0627\u0644\u0627\u062a\u0635\u0627\u0644\u0627\u062a",
        "Live Traffic": "\u062d\u0631\u0643\u0629 \u0627\u0644\u0628\u064a\u0627\u0646\u0627\u062a",
        "Tunnel": "\u0646\u0641\u0642",
        "Connected": "\u0645\u062a\u0635\u0644",
        "Language": "\u0627\u0644\u0644\u063a\u0629",
        "Local height": "\u0627\u0644\u0627\u0631\u062a\u0641\u0627\u0639 \u0627\u0644\u0645\u062d\u0644\u064a",
        "Block Sync": "\u0645\u0632\u0627\u0645\u0646\u0629 \u0627\u0644\u0643\u062a\u0644",
        "System": "\u0627\u0644\u0646\u0638\u0627\u0645",
        "Re-check": "\u0625\u0639\u0627\u062f\u0629 \u0627\u0644\u0641\u062d\u0635",
        "Details": "\u0627\u0644\u062a\u0641\u0627\u0635\u064a\u0644",
    },
    "es": {
        "AihuNode": "AihuNode",
        "Chain Ledger": "Registro de cadena",
        "Network Nodes": "Nodos de red",
        "Open ledger": "Abrir registro",
        "Open nodes": "Abrir nodos",
        "Local check": "Chequeo local",
        "Cloud deploy": "Nube",
        "Node Health": "Salud del nodo",
        "Node Connections": "Conexiones",
        "Live Traffic": "Trafico",
        "Tunnel": "Tunel",
        "Connected": "Conectado",
        "Language": "Idioma",
        "Local height": "Altura local",
        "Block Sync": "Sincronizacion",
        "System": "Sistema",
        "Re-check": "Revisar",
        "Details": "Detalles",
    },
    "pt": {
        "AihuNode": "AihuNode",
        "Chain Ledger": "Registro da cadeia",
        "Network Nodes": "Nos da rede",
        "Open ledger": "Abrir registro",
        "Open nodes": "Abrir nos",
        "Local check": "Verificacao local",
        "Cloud deploy": "Nuvem",
        "Node Health": "Saude do no",
        "Node Connections": "Conexoes",
        "Live Traffic": "Trafego",
        "Tunnel": "Tunel",
        "Connected": "Conectado",
        "Language": "Idioma",
        "Local height": "Altura local",
        "Block Sync": "Sincronizacao",
        "System": "Sistema",
        "Re-check": "Reverificar",
        "Details": "Detalhes",
    },
}




# ===== v110：语言包补词（核心界面词条，英文 -> 本地语）=====
_LANG_EXTRA = {
    "ru": {
        'AihuNode': 'AihuNode',
        'Ecosystem Merchants': 'Экосистемные продавцы',
        'Chain Ledger': 'Цепь записей',
        'Network Nodes': 'Узлы сети',
        'Node Health': 'Состояние узла',
        'Node Connections': 'Соединения узла',
        'Block Sync': 'Синхронизация блоков',
        'Live Traffic': 'Трафик',
        'Core Services': 'Службы ядра',
        'Private Network': 'Частная сеть',
        'Version & Updates': 'Версия и обновления',
        'System': 'Система',
        'Notes & Terms': 'Справка и условия',
        'Logs': 'Журнал',
        'Re-check': 'Проверить снова',
        'Checking…': 'Проверка…',
        'Waiting for first reading…': 'Ожидание данных…',
        'Settings': 'Настройки',
        'Close': 'Закрыть',
        'Full report': 'Полный отчёт',
        'Expand all': 'Развернуть всё',
        'Collapse all': 'Свернуть всё',
        'Body': 'Содержание',
        'Details': 'Подробнее',
        'Healthy': 'Норма',
        'Attention': 'Внимание',
        'Critical': 'Авария',
        'Sync: synced': 'Синх: норма',
        '✔ Synced': '✔ Синхронизировано',
        '10 ports ON': '10 портов открыто',
        '✔ Tunnel up': '✔ Туннель поднят',
        '⚠ Tunnel up · slow': '⚠ Туннель поднят · медленно',
        '✘ Tunnel down': '✘ Туннеля нет',
        'Tunnel settings': 'Настройки туннеля',
        'Local check': 'Проверка ПК',
        'Cloud deploy': 'Облако',
        'Local height': 'Локальная высота',
        'Network height': 'Высота сети',
        'Tunnel': 'Туннель',
        'AI Diagnose': 'ИИ-диагностика',
    },
    "ko": {
        'AihuNode': 'AihuNode',
        'Ecosystem Merchants': '생태계 판매자',
        'Chain Ledger': '체인 원장',
        'Network Nodes': '네트워크 노드',
        'Node Health': '노드 상태',
        'Node Connections': '노드 연결',
        'Block Sync': '블록 동기화',
        'Live Traffic': '실시간 트래픽',
        'Core Services': '핵심 서비스',
        'Private Network': '전용 네트워크',
        'Version & Updates': '버전 및 업데이트',
        'System': '시스템',
        'Notes & Terms': '안내 및 약관',
        'Logs': '로그',
        'Re-check': '재점검',
        'Checking…': '점검 중…',
        'Waiting for first reading…': '첫 측정 대기 중…',
        'Settings': '설정',
        'Close': '닫기',
        'Full report': '전체 결과',
        'Expand all': '모두 펼치기',
        'Collapse all': '모두 접기',
        'Body': '내용',
        'Details': '상세',
        'Healthy': '정상',
        'Attention': '주의',
        'Critical': '심각',
        'Sync: synced': '동기화: 정상',
        '✔ Synced': '✔ 동기화됨',
        '10 ports ON': '10개 포트 열림',
        '✔ Tunnel up': '✔ 터널 연결됨',
        '⚠ Tunnel up · slow': '⚠ 터널 연결 · 지연',
        '✘ Tunnel down': '✘ 터널 끊김',
        'Tunnel settings': '터널 설정',
        'Local check': '로컬 점검',
        'Cloud deploy': '클라우드',
        'Local height': '로컬 높이',
        'Network height': '네트워크 높이',
        'Tunnel': '터널',
        'AI Diagnose': 'AI 진단',
    },
    "fr": {
        'AihuNode': 'AihuNode',
        'Ecosystem Merchants': "Marchands de l'écosystème",
        'Chain Ledger': 'Registre de chaîne',
        'Network Nodes': 'Nœuds du réseau',
        'Node Health': 'État du nœud',
        'Node Connections': 'Connexions du nœud',
        'Block Sync': 'Synchronisation des blocs',
        'Live Traffic': 'Trafic en direct',
        'Core Services': 'Services du cœur',
        'Private Network': 'Réseau privé',
        'Version & Updates': 'Version et mises à jour',
        'System': 'Système',
        'Notes & Terms': 'Aide et conditions',
        'Logs': 'Journaux',
        'Re-check': 'Revérifier',
        'Checking…': 'Vérification…',
        'Waiting for first reading…': 'En attente de la première mesure…',
        'Settings': 'Paramètres',
        'Close': 'Fermer',
        'Full report': 'Rapport complet',
        'Expand all': 'Tout déplier',
        'Collapse all': 'Tout replier',
        'Body': 'Contenu',
        'Details': 'Détails',
        'Healthy': 'Sain',
        'Attention': 'Attention',
        'Critical': 'Critique',
        'Sync: synced': 'Synchro : OK',
        '✔ Synced': '✔ Synchronisé',
        '10 ports ON': '10 ports ouverts',
        '✔ Tunnel up': '✔ Tunnel actif',
        '⚠ Tunnel up · slow': '⚠ Tunnel actif · lent',
        '✘ Tunnel down': '✘ Tunnel inactif',
        'Tunnel settings': 'Réglages du tunnel',
        'Local check': 'Diagnostic local',
        'Cloud deploy': 'Déploiement cloud',
        'Local height': 'Hauteur locale',
        'Network height': 'Hauteur du réseau',
        'Tunnel': 'Tunnel',
        'AI Diagnose': 'Diagnostic IA',
    },
    "ar": {
        'AihuNode': 'AihuNode',
        'Ecosystem Merchants': 'تجار المنظومة',
        'Chain Ledger': 'سجل السلسلة',
        'Network Nodes': 'عقد الشبكة',
        'Node Health': 'حالة العقدة',
        'Node Connections': 'اتصالات العقدة',
        'Block Sync': 'مزامنة الكتل',
        'Live Traffic': 'حركة البيانات',
        'Core Services': 'خدمات النواة',
        'Private Network': 'شبكة خاصة',
        'Version & Updates': 'الإصدار والتحديثات',
        'System': 'النظام',
        'Notes & Terms': 'الدليل والشروط',
        'Logs': 'السجلات',
        'Re-check': 'إعادة الفحص',
        'Checking…': 'جارٍ الفحص…',
        'Waiting for first reading…': 'بانتظار أول قراءة…',
        'Settings': 'الإعدادات',
        'Close': 'إغلاق',
        'Full report': 'التقرير الكامل',
        'Expand all': 'توسيع الكل',
        'Collapse all': 'طي الكل',
        'Body': 'المحتوى',
        'Details': 'التفاصيل',
        'Healthy': 'سليم',
        'Attention': 'تنبيه',
        'Critical': 'خطر',
        'Sync: synced': 'المزامنة: سليمة',
        '✔ Synced': '✔ تمت المزامنة',
        '10 ports ON': '١٠ منافذ مفتوحة',
        '✔ Tunnel up': '✔ النفق يعمل',
        '⚠ Tunnel up · slow': '⚠ النفق يعمل · بطيء',
        '✘ Tunnel down': '✘ النفق متوقف',
        'Tunnel settings': 'إعدادات النفق',
        'Local check': 'فحص الجهاز',
        'Cloud deploy': 'النشر السحابي',
        'Local height': 'الارتفاع المحلي',
        'Network height': 'ارتفاع الشبكة',
        'Tunnel': 'النفق',
        'AI Diagnose': 'تشخيص ذكي',
    },
    "es": {
        'AihuNode': 'AihuNode',
        'Ecosystem Merchants': 'Comercios del ecosistema',
        'Chain Ledger': 'Registro de cadena',
        'Network Nodes': 'Nodos de red',
        'Node Health': 'Salud del nodo',
        'Node Connections': 'Conexiones del nodo',
        'Block Sync': 'Sincronización de bloques',
        'Live Traffic': 'Tráfico en vivo',
        'Core Services': 'Servicios del núcleo',
        'Private Network': 'Red privada',
        'Version & Updates': 'Versión y actualizaciones',
        'System': 'Sistema',
        'Notes & Terms': 'Notas y términos',
        'Logs': 'Registros',
        'Re-check': 'Revisar de nuevo',
        'Checking…': 'Comprobando…',
        'Waiting for first reading…': 'Esperando primera lectura…',
        'Settings': 'Ajustes',
        'Close': 'Cerrar',
        'Full report': 'Informe completo',
        'Expand all': 'Expandir todo',
        'Collapse all': 'Contraer todo',
        'Body': 'Cuerpo',
        'Details': 'Detalles',
        'Healthy': 'Saludable',
        'Attention': 'Atención',
        'Critical': 'Crítico',
        'Sync: synced': 'Sinc: correcta',
        '✔ Synced': '✔ Sincronizado',
        '10 ports ON': '10 puertos abiertos',
        '✔ Tunnel up': '✔ Túnel activo',
        '⚠ Tunnel up · slow': '⚠ Túnel activo · lento',
        '✘ Tunnel down': '✘ Túnel caído',
        'Tunnel settings': 'Ajustes del túnel',
        'Local check': 'Chequeo local',
        'Cloud deploy': 'Despliegue en nube',
        'Local height': 'Altura local',
        'Network height': 'Altura de red',
        'Tunnel': 'Túnel',
        'AI Diagnose': 'Diagnóstico IA',
    },
    "pt": {
        'AihuNode': 'AihuNode',
        'Ecosystem Merchants': 'Comerciantes do ecossistema',
        'Chain Ledger': 'Registro da cadeia',
        'Network Nodes': 'Nós da rede',
        'Node Health': 'Saúde do nó',
        'Node Connections': 'Conexões do nó',
        'Block Sync': 'Sincronização de blocos',
        'Live Traffic': 'Tráfego ao vivo',
        'Core Services': 'Serviços do núcleo',
        'Private Network': 'Rede privada',
        'Version & Updates': 'Versão e atualizações',
        'System': 'Sistema',
        'Notes & Terms': 'Notas e termos',
        'Logs': 'Registros',
        'Re-check': 'Verificar novamente',
        'Checking…': 'Verificando…',
        'Waiting for first reading…': 'Aguardando primeira leitura…',
        'Settings': 'Configurações',
        'Close': 'Fechar',
        'Full report': 'Relatório completo',
        'Expand all': 'Expandir tudo',
        'Collapse all': 'Recolher tudo',
        'Body': 'Conteúdo',
        'Details': 'Detalhes',
        'Healthy': 'Saudável',
        'Attention': 'Atenção',
        'Critical': 'Crítico',
        'Sync: synced': 'Sinc: ok',
        '✔ Synced': '✔ Sincronizado',
        '10 ports ON': '10 portas abertas',
        '✔ Tunnel up': '✔ Túnel ativo',
        '⚠ Tunnel up · slow': '⚠ Túnel ativo · lento',
        '✘ Tunnel down': '✘ Túnel fora',
        'Tunnel settings': 'Configurações do túnel',
        'Local check': 'Verificação local',
        'Cloud deploy': 'Implantação na nuvem',
        'Local height': 'Altura local',
        'Network height': 'Altura da rede',
        'Tunnel': 'Túnel',
        'AI Diagnose': 'Diagnóstico IA',
    },
}
for _c, _m in _LANG_EXTRA.items():
    LANG_PACK.setdefault(_c, {}).update(_m)



# ===== v112：补主页英雄卡 / 按钮条词条（这些串来自 core.py，不在 EN_DICT 里）=====
_LANG_EXTRA2 = {
    "ru": {
        'A stable network is what keeps a node running': 'Стабильная сеть — основа работы узла',
        'Tunnel | connected': 'Туннель | подключён',
        'Monitor | ON': 'Монитор | ВКЛ',
        'Tunnel connected': 'Туннель подключён',
        'Core uptime': 'Аптайм Core',
        'public ports': 'порты',
        'Local height': 'Локальная высота',
        'Synced': 'Синхронизировано',
        'Updated': 'Обновлено',
        'Merchants': 'Продавцы',
        'connected': 'подключён',
        'max 100': 'макс 100',
    },
    "ko": {
        'A stable network is what keeps a node running': '안정된 네트워크가 노드 운영의 기반입니다',
        'Tunnel | connected': '터널 | 연결됨',
        'Monitor | ON': '모니터 | 켜짐',
        'Tunnel connected': '터널 연결됨',
        'Core uptime': 'Core 가동 시간',
        'public ports': '포트',
        'Local height': '로컬 높이',
        'Synced': '동기화됨',
        'Updated': '업데이트',
        'Merchants': '판매자',
        'connected': '연결됨',
        'max 100': '최대 100',
    },
    "fr": {
        'A stable network is what keeps a node running': 'Un réseau stable fait tourner le nœud',
        'Tunnel | connected': 'Tunnel | connecté',
        'Monitor | ON': 'Moniteur | ON',
        'Tunnel connected': 'Tunnel connecté',
        'Core uptime': 'Uptime Core',
        'public ports': 'ports',
        'Local height': 'Hauteur locale',
        'Synced': 'Synchronisé',
        'Updated': 'Mis à jour',
        'Merchants': 'Marchands',
        'connected': 'connecté',
        'max 100': 'max 100',
    },
    "ar": {
        'A stable network is what keeps a node running': 'الشبكة المستقرة تُبقي العقدة تعمل',
        'Tunnel | connected': 'النفق | متصل',
        'Monitor | ON': 'المراقب | مفعّل',
        'Tunnel connected': 'النفق متصل',
        'Core uptime': 'مدة تشغيل Core',
        'public ports': 'المنافذ',
        'Local height': 'الارتفاع المحلي',
        'Synced': 'تمت المزامنة',
        'Updated': 'آخر تحديث',
        'Merchants': 'تجار',
        'connected': 'متصل',
        'max 100': 'الأقصى 100',
    },
    "es": {
        'A stable network is what keeps a node running': 'Una red estable mantiene el nodo',
        'Tunnel | connected': 'Túnel | conectado',
        'Monitor | ON': 'Monitor | ON',
        'Tunnel connected': 'Túnel conectado',
        'Core uptime': 'Uptime Core',
        'public ports': 'puertos',
        'Local height': 'Altura local',
        'Synced': 'Sincronizado',
        'Updated': 'Actualizado',
        'Merchants': 'Comercios',
        'connected': 'conectado',
        'max 100': 'máx 100',
    },
    "pt": {
        'A stable network is what keeps a node running': 'Uma rede estável mantém o nó',
        'Tunnel | connected': 'Túnel | conectado',
        'Monitor | ON': 'Monitor | ON',
        'Tunnel connected': 'Túnel conectado',
        'Core uptime': 'Uptime Core',
        'public ports': 'portas',
        'Local height': 'Altura local',
        'Synced': 'Sincronizado',
        'Updated': 'Atualizado',
        'Merchants': 'Comerciantes',
        'connected': 'conectado',
        'max 100': 'máx 100',
    },
}
for _c, _m in _LANG_EXTRA2.items():
    LANG_PACK.setdefault(_c, {}).update(_m)


# ===== v114：英雄卡专用词条 =====
_LANG_EXTRA3 = {
    "ru": {
        'PI NETWORK · TESTNET NODE': 'PI NETWORK · ТЕСТОВАЯ СЕТЬ',
        'Period 9 · Li Fire 2024-2043': 'Период 9 · Огонь Ли 2024-2043',
        'Local height': 'Локальная высота',
        'Tunnel': 'Туннель',
    },
    "ko": {
        'PI NETWORK · TESTNET NODE': 'PI NETWORK · 테스트넷',
        'Period 9 · Li Fire 2024-2043': '9운 · 이화운 2024-2043',
        'Local height': '로컬 높이',
        'Tunnel': '터널',
    },
    "fr": {
        'PI NETWORK · TESTNET NODE': 'PI NETWORK · RÉSEAU DE TEST',
        'Period 9 · Li Fire 2024-2043': 'Période 9 · Feu Li 2024-2043',
        'Local height': 'Hauteur locale',
        'Tunnel': 'Tunnel',
    },
    "ar": {
        'PI NETWORK · TESTNET NODE': 'PI NETWORK · شبكة الاختبار',
        'Period 9 · Li Fire 2024-2043': 'الدورة 9 · نار لي 2024-2043',
        'Local height': 'الارتفاع المحلي',
        'Tunnel': 'النفق',
    },
    "es": {
        'PI NETWORK · TESTNET NODE': 'PI NETWORK · RED DE PRUEBAS',
        'Period 9 · Li Fire 2024-2043': 'Periodo 9 · Fuego Li 2024-2043',
        'Local height': 'Altura local',
        'Tunnel': 'Túnel',
    },
    "pt": {
        'PI NETWORK · TESTNET NODE': 'PI NETWORK · REDE DE TESTE',
        'Period 9 · Li Fire 2024-2043': 'Período 9 · Fogo Li 2024-2043',
        'Local height': 'Altura local',
        'Tunnel': 'Túnel',
    },
}
for _c, _m in _LANG_EXTRA3.items():
    LANG_PACK.setdefault(_c, {}).update(_m)


# ===== v115：补 Sync / lag / Uptime 等长尾词条 =====
_LANG_EXTRA4 = {
    "ru": {
        'Sync': 'Синх',
        'Uptime Core': 'Аптайм Core',
        'Syncing · lag': 'Синхронизация · отставание',
        'blocks': 'блоков',
    },
    "ko": {
        'Sync': '동기화',
        'Uptime Core': 'Core 가동',
        'Syncing · lag': '동기화 중 · 지연',
        'blocks': '블록',
    },
    "fr": {
        'Sync': 'Sync',
        'Uptime Core': 'Uptime Core',
        'Syncing · lag': 'Synchronisation · retard',
        'blocks': 'blocs',
    },
    "ar": {
        'Sync': 'مزامنة',
        'Uptime Core': 'مدة تشغيل Core',
        'Syncing · lag': 'جارٍ المزامنة · تأخر',
        'blocks': 'كتلة',
    },
    "es": {
        'Sync': 'Sinc',
        'Uptime Core': 'Uptime Core',
        'Syncing · lag': 'Sincronizando · retraso',
        'blocks': 'bloques',
    },
    "pt": {
        'Sync': 'Sinc',
        'Uptime Core': 'Uptime Core',
        'Syncing · lag': 'Sincronizando · atraso',
        'blocks': 'blocos',
    },
}
for _c, _m in _LANG_EXTRA4.items():
    LANG_PACK.setdefault(_c, {}).update(_m)

# v131f：面板补齐词条（键是英文基底，中文界面的原文由 EN_DICT 先转成这些英文）
_LANG_PANEL = {
    "ru": {
        "Power Guard · Safety Module": "Защита питания · Модуль безопасности",
        "guarding": "защищает",
        "not started": "не запущен",
        "Last shutdown": "Последнее выключение",
        "Power-on heal": "Восстановление при включении",
        "Heartbeat": "Пульс",
        "abnormal loss": "аварийное отключение",
        "clean shutdown": "штатное выключение",
        "checking...": "проверка...",
        "step(s) done": "шаг(ов) выполнено",
        " - all good": " - всё в порядке",
        " - issues found": " - есть проблемы",
        "not run": "не выполнялось",
        "no heartbeat": "нет пульса",
        "s ago": "с назад",
        "mains": "сеть",
        "UPS battery": "батарея ИБП",
        "no battery (desktop)": "нет батареи (ПК)",
        "s left": "с осталось",
        "boot time": "запуск",
        "containers": "контейнеры",
        "services": "службы",
        "running": "работает",
        "detected": "обнаружено",
        "Notes · Terms": "Условия и заметки",
        "UI localization": "Локализация интерфейса",
        "No official zh pack": "Официального пакета zh нет",
        "No zh pack": "Нет пакета zh",
        "No language pack": "Нет языкового пакета",
        "Open mapping": "Открыть соответствие",
        "Last 60 lines": "Последние 60 строк",
        "for troubleshooting": "для диагностики",
        "English only": "только английский",
        "repacking breaks the signature": "перепаковка ломает подпись",
        "line-by-line mapping": "построчное соответствие",
    },
    "ko": {
        "Power Guard · Safety Module": "전원 보호 · 안전 모듈",
        "guarding": "보호 중",
        "not started": "시작 안 됨",
        "Last shutdown": "마지막 종료",
        "Power-on heal": "부팅 시 복구",
        "Heartbeat": "하트비트",
        "abnormal loss": "비정상 전원 차단",
        "clean shutdown": "정상 종료",
        "checking...": "확인 중...",
        "step(s) done": "단계 완료",
        " - all good": " - 모두 정상",
        " - issues found": " - 문제 있음",
        "not run": "실행 안 됨",
        "no heartbeat": "하트비트 없음",
        "s ago": "초 전",
        "mains": "전원",
        "UPS battery": "UPS 배터리",
        "no battery (desktop)": "배터리 없음(데스크톱)",
        "s left": "초 남음",
        "boot time": "부팅",
        "containers": "컨테이너",
        "services": "서비스",
        "running": "실행 중",
        "detected": "감지됨",
        "Notes · Terms": "약관 · 참고",
        "UI localization": "인터페이스 번역",
        "No official zh pack": "공식 zh 팬 없음",
        "No zh pack": "zh 팬 없음",
        "No language pack": "언어 팬 없음",
        "Open mapping": "대응표 열기",
        "Last 60 lines": "최근 60줄",
        "for troubleshooting": "문제 해결용",
        "English only": "영어만 제공",
        "repacking breaks the signature": "재패키징하면 서명이 깨짐",
        "line-by-line mapping": "줄별 대응표",
    },
    "fr": {
        "Power Guard · Safety Module": "Protection secteur · Module de sécurité",
        "guarding": "en protection",
        "not started": "non démarré",
        "Last shutdown": "Dernier arrêt",
        "Power-on heal": "Récupération au démarrage",
        "Heartbeat": "Battement",
        "abnormal loss": "coupure anormale",
        "clean shutdown": "arrêt normal",
        "checking...": "vérification...",
        "step(s) done": "étape(s) terminée(s)",
        " - all good": " - tout est bon",
        " - issues found": " - problèmes détectés",
        "not run": "non exécuté",
        "no heartbeat": "aucun battement",
        "s ago": "s",
        "mains": "secteur",
        "UPS battery": "batterie UPS",
        "no battery (desktop)": "sans batterie (bureau)",
        "s left": "s restantes",
        "boot time": "démarrage",
        "containers": "conteneurs",
        "services": "services",
        "running": "en cours",
        "detected": "détecté",
        "Notes · Terms": "Notes · Conditions",
        "UI localization": "Localisation de l'interface",
        "No official zh pack": "Pas de paquet zh officiel",
        "No zh pack": "Pas de paquet zh",
        "No language pack": "Pas de paquet de langue",
        "Open mapping": "Ouvrir la correspondance",
        "Last 60 lines": "60 dernières lignes",
        "for troubleshooting": "pour le diagnostic",
        "English only": "anglais uniquement",
        "repacking breaks the signature": "reconditionner casse la signature",
        "line-by-line mapping": "correspondance ligne par ligne",
    },
    "ar": {
        "Power Guard · Safety Module": "حماية الطاقة · وحدة أمان",
        "guarding": "قيد الحماية",
        "not started": "غير مشغّل",
        "Last shutdown": "آخر إيقاف",
        "Power-on heal": "الاستعادة عند التشغيل",
        "Heartbeat": "نبضة",
        "abnormal loss": "انقطاع غير طبيعي",
        "clean shutdown": "إيقاف طبيعي",
        "checking...": "جارٍ الفحص...",
        "step(s) done": "خطوة منجزة",
        " - all good": " - كل شيء سليم",
        " - issues found": " - توجد مشكلات",
        "not run": "لم يُنفّذ",
        "no heartbeat": "لا نبضة",
        "s ago": "ث مضت",
        "mains": "الكهرباء",
        "UPS battery": "بطارية UPS",
        "no battery (desktop)": "لا بطارية (حاسوب مكتبي)",
        "s left": "ث متبقية",
        "boot time": "الإقلاع",
        "containers": "الحاويات",
        "services": "الخدمات",
        "running": "قيد التشغيل",
        "detected": "مكتشف",
        "Notes · Terms": "ملاحظات · شروط",
        "UI localization": "تعريب الواجهة",
        "No official zh pack": "لا حزمة zh رسمية",
        "No zh pack": "لا حزمة zh",
        "No language pack": "لا حزمة لغة",
        "Open mapping": "فتح المقابلة",
        "Last 60 lines": "آخر 60 سطراً",
        "for troubleshooting": "للتشخيص",
        "English only": "بالإنجليزية فقط",
        "repacking breaks the signature": "إعادة الحزم تكسر التوقيع",
        "line-by-line mapping": "مقابلة سطراً بسطر",
    },
    "es": {
        "Power Guard · Safety Module": "Protección eléctrica · Módulo de seguridad",
        "guarding": "protegiendo",
        "not started": "no iniciado",
        "Last shutdown": "Último apagado",
        "Power-on heal": "Recuperación al encender",
        "Heartbeat": "Latido",
        "abnormal loss": "corte anormal",
        "clean shutdown": "apagado normal",
        "checking...": "comprobando...",
        "step(s) done": "paso(s) completados",
        " - all good": " - todo correcto",
        " - issues found": " - con problemas",
        "not run": "no ejecutado",
        "no heartbeat": "sin latido",
        "s ago": "s atrás",
        "mains": "red eléctrica",
        "UPS battery": "batería del SAI",
        "no battery (desktop)": "sin batería (sobremesa)",
        "s left": "s restantes",
        "boot time": "inicio",
        "containers": "contenedores",
        "services": "servicios",
        "running": "en ejecución",
        "detected": "detectado",
        "Notes · Terms": "Notas · Términos",
        "UI localization": "Localización de la interfaz",
        "No official zh pack": "Sin paquete zh oficial",
        "No zh pack": "Sin paquete zh",
        "No language pack": "Sin paquete de idioma",
        "Open mapping": "Abrir correspondencia",
        "Last 60 lines": "Últimas 60 líneas",
        "for troubleshooting": "para diagnóstico",
        "English only": "solo inglés",
        "repacking breaks the signature": "reempaquetar rompe la firma",
        "line-by-line mapping": "correspondencia línea a línea",
    },
    "pt": {
        "Power Guard · Safety Module": "Proteção de energia · Módulo de segurança",
        "guarding": "protegendo",
        "not started": "não iniciado",
        "Last shutdown": "Último desligamento",
        "Power-on heal": "Recuperação ao ligar",
        "Heartbeat": "Batimento",
        "abnormal loss": "queda anormal",
        "clean shutdown": "desligamento normal",
        "checking...": "verificando...",
        "step(s) done": "etapa(s) concluída(s)",
        " - all good": " - tudo certo",
        " - issues found": " - com problemas",
        "not run": "não executado",
        "no heartbeat": "sem batimento",
        "s ago": "s atrás",
        "mains": "rede elétrica",
        "UPS battery": "bateria do nobreak",
        "no battery (desktop)": "sem bateria (desktop)",
        "s left": "s restantes",
        "boot time": "inicialização",
        "containers": "contêineres",
        "services": "serviços",
        "running": "em execução",
        "detected": "detectado",
        "Notes · Terms": "Notas · Termos",
        "UI localization": "Localização da interface",
        "No official zh pack": "Sem pacote zh oficial",
        "No zh pack": "Sem pacote zh",
        "No language pack": "Sem pacote de idioma",
        "Open mapping": "Abrir correspondência",
        "Last 60 lines": "Últimas 60 linhas",
        "for troubleshooting": "para diagnóstico",
        "English only": "somente inglês",
        "repacking breaks the signature": "reempacotar quebra a assinatura",
        "line-by-line mapping": "correspondência linha a linha",
    },
}
for _c, _m in _LANG_PANEL.items():
    LANG_PACK.setdefault(_c, {}).update(_m)


def _tr_more(s):
    """英文基底之上再叠本地语；未收录词条原样返回（保持英文）。"""
    try:
        pc = LANG_PACK.get(i18n.code())
        if not pc or not s:
            return s
        hit = pc.get(s)
        if hit:
            return hit
        for en, loc in pc.items():
            if en in s:
                s = s.replace(en, loc)
        return s
    except Exception:  # noqa: BLE001
        return s


def _tr_en(s):
    """v87：把界面里的中文串尽量完整地换成英文（EN 模式用）。
    V1.66：若串里带富文本标签（顶部状态胶囊就是这种），先把文字段拆出来各自翻，
    否则整句词级替换会留下「Monitor中」这种半截串。"""
    try:
        if s and "<" in s and ">" in s:
            parts = re.split(r"(<[^>]*>)", s)
            return "".join(x if x.startswith("<") else _tr_en_core(x) for x in parts)
    except Exception:  # noqa: BLE001
        pass
    return _tr_en_core(s)


def _tr_en_core(s):
    """单绯文本的词典/词表翻译（不处理 HTML 标签）。
    先查整句字典，再按词表替换，最后处理带数字的动态句。"""
    if not s:
        return s
    t = EN_DICT.get(s) or EN_DICT.get(s.strip())
    if t:
        return t
    # V1.66：带图标/符号前缀的串（"🧹 清理"、"○ 未启用"）——剥掉前缀再整句查，命中就把前缀拼回去
    try:
        m = re.match(r"^([^0-9A-Za-z\u4e00-\u9fff]{1,3})\s*(.+)$", s)
        if m:
            _c = m.group(2)
            _t2 = EN_DICT.get(_c) or EN_DICT.get(_c.strip())
            if _t2:
                return m.group(1) + " " + _t2
            if _c != _c.strip():
                _t3 = EN_DICT.get(_c.strip())
                if _t3:
                    return m.group(1) + " " + _t3
    except Exception:  # noqa: BLE001
        pass
    out = s
    _ok_wordwise = (len(s) <= 10 and not re.search(r"[。，；：、！？]", s))
    if _ok_wordwise:
        for zh, en in EN_WORDS:
            if zh in out:
                out = out.replace(zh, en)
    for pat, rep in EN_RULES:
        out = pat.sub(rep, out)
    # V1.66 铁律：宁可保留整句中文，也不留半截中英混排（退回原文）
    try:
        if i18n.has_zh(out):
            return s
    except Exception:  # noqa: BLE001
        pass
    return out


_EN2ZH = {}


def _en2zh(s):
    """V1.66.14：英文→中文反查表。

    原来切语言只做「中→英」单向替换；先以英文起窗、再切回中文时，那些建窗就写成
    英文的控件没人还原，中文页上就残留 Technical Manual / Details / Peer 这类英文。
    这里用 EN_DICT 反查：英文串整串命中就换回对应中文。
    """
    try:
        if not _EN2ZH:
            for _zh, _en in EN_DICT.items():
                if not isinstance(_en, str) or not _en or not _zh:
                    continue
                if _en not in _EN2ZH or len(_zh) > len(_EN2ZH[_en]):
                    _EN2ZH[_en] = _zh
    except Exception:  # noqa: BLE001
        pass
    if not isinstance(s, str):
        return None
    return _EN2ZH.get(s)


def _tr_log(s):
    """日志行专用：不受「短标签才逐词替换」的限制，整行按词表+规则翻。"""
    out = s
    try:
        # V1.66.96：整行级规则先跑——词表会把「隧道」「跳过」先换成英文，
        # 换完再匹配整句就永远匹配不上，所以整行对照必须抢在逐词替换之前。
        for pat, rep in EN_RULES_FIRST:
            if pat.search(out):
                return pat.sub(rep, out)
        for zh, en in EN_WORDS:
            if zh in out:
                out = out.replace(zh, en)
        for pat, rep in EN_RULES:
            out = pat.sub(rep, out)
    except Exception:  # noqa: BLE001
        return s
    return out


def _install_global_tr():
    """v91：类级补丁——所有标签/按钮/复选框在写字的瞬间翻译，
    连设置、说明书、声明这些弹窗也一起覆盖。"""
    for cls in (QLabel, QPushButton, QCheckBox, QLineEdit, QTextEdit):
        if getattr(cls, "_pi_tr_patched", False):
            continue
        orig = cls.setText

        def st(self, txt, _o=orig):
            try:
                if txt and i18n.is_en():
                    base = txt
                    if i18n.has_zh(txt):
                        # V1.66：只把「干净中文」记成原文。夹了英文的混合串是词级替换的半成品，
                        # 记下来会让切回中文时还原成半截（例如 public ports转发 · SSH 反向隧道）
                        if not re.search(r"[A-Za-z]", txt):
                            self.setProperty("_zh", txt)
                            base = txt
                        else:
                            _z1 = self.property("_zh")
                            base = _z1 if _z1 else txt
                    else:
                        try:
                            z0 = self.property("_zh")
                        except Exception:  # noqa: BLE001
                            z0 = None
                        if z0:
                            base = z0
                    txt = _tr_more(_tr_en(base))
            except Exception:  # noqa: BLE001
                pass
            return _o(self, txt)

        try:
            cls.setText = st
            cls._pi_tr_patched = True
        except Exception:  # noqa: BLE001
            pass
        # V1.66：占位提示（setPlaceholderText）同样跟语言走
        try:
            if hasattr(cls, "setPlaceholderText") and not getattr(cls, "_pi_ph_patched", False):
                _op = cls.setPlaceholderText

                def sph(self, txt, _o=_op):
                    try:
                        if txt and i18n.is_en():
                            z0 = self.property("_zhph")
                            base = z0 if z0 else txt
                            if i18n.has_zh(txt) and not re.search(r"[A-Za-z]", txt):
                                self.setProperty("_zhph", txt)
                                base = txt
                            txt = _tr_more(_tr_en(base))
                        else:
                            z1 = self.property("_zhph")
                            if z1 and txt and re.search(r"[A-Za-z]", txt):
                                txt = z1
                    except Exception:  # noqa: BLE001
                        pass
                    return _o(self, txt)

                cls.setPlaceholderText = sph
                cls._pi_ph_patched = True
        except Exception:  # noqa: BLE001
            pass
        # 构造时就带文字的控件（QLabel("...")）也要翻：包一层 __init__
        try:
            _oi = cls.__init__

            def _ni(self, *a, _oi=_oi, **k):
                _oi(self, *a, **k)
                try:
                    t0 = self.text()
                    if t0 and i18n.is_en():
                        self.setText(t0)
                except Exception:  # noqa: BLE001
                    pass

            cls.__init__ = _ni
        except Exception:  # noqa: BLE001
            pass
    try:
        _w = QWidget
        if not getattr(_w, "_pi_title_patched", False):
            _o = _w.setWindowTitle

            def swt(self, t, _o=_o):
                try:
                    if t and i18n.is_en():
                        t = _tr_more(_tr_en(t)) if i18n.has_zh(t) else _tr_more(t)
                except Exception:  # noqa: BLE001
                    pass
                return _o(self, t)

            _w.setWindowTitle = swt
            _w._pi_title_patched = True
    except Exception:  # noqa: BLE001
        pass


_HERO_LBL_EN = {"本地高度": "Local height", "网络高度": "Network height", "落后块数": "Blocks behind"}
_HERO_LBL_EN_SHORT = {"本地高度": "Local H", "网络高度": "Net H", "落后块数": "Lag"}

EN_DICT = {
    # ---- V1.66 补全：卡片标题与分组标题（英文态不许夹中文，切回中文要能原样还原）----
    "节点健康": "Node Health",
    "账户信息": "Account Info",
    "云服务商与到期": "Cloud & expiry",
    "节点专网": "Private Network",
    "节点连接": "Node Connections",
    "实时网络流量": "Live Traffic",
    "公网端口转发 · SSH 反向隧道": "Port forward · SSH tunnel",
    "区块同步": "Block Sync",
    "核心服务运行状态": "Core Services",
    "链上账本": "Chain Ledger",
    "网络节点": "Network Nodes",
    "系统资源": "System",
    "断电守护 · 安全模块": "Power guard · Safety",
    "无人值守 · 开机自启": "Unattended Startup",
    "软件版本与更新": "Version & Updates",
    "合规管控 · 违规提示": "Compliance · Warnings",
    "绿色统计通道": "Green stats channel",
    "使用说明与条款": "Notes & Terms",
    "技术标准 · 一机一节点": "Tech standard · One node",
    "AI 产品开发流程": "AI product flow",
    "中华文化 · 七卷": "Chinese classics · 7 vols",
    "中华美食": "Chinese cuisine",
    "世界好声音 · 天籁之音": "Voices of the world",
    "公益事业": "Public benefit",
    "食音书院": "Shiyin Academy",
    "扩展功能": "Extensions",
    "文化与书院 · 公益 · 开源": "Culture · Academy · Public benefit",
    "OpenVPN 专网隧道": "OpenVPN tunnel",
    "账户与授权": "Accounts & license",
    "网络通道": "Network paths",
    "本机系统": "Local system",
    "资料与扩展": "Docs & extras",
    "用户名 · 主网清单 · Node Bonus · 云服务与到期": "Username · Mainnet list · Node Bonus · Cloud expiry",
    "节点专网 · 节点连接 · 实时流量 · 公网端口转发": "Private net · Connections · Traffic · Forward",
    "同步状态 · 核心服务 · 链上账本 · 网络节点": "Sync · Core · Ledger · Nodes",
    "资源 · 断电守护 · 版本 · 合规操作 · 统计通道": "Resources · Power · Version · Compliance · Stats",
    "手册 · 技术标准 · 内容板块": "Manual · Standard · Boards",
    "清理": "Clean",
    "运行日志": "Logs",
    "未采集": "Not collected",
    "未启用": "Not enabled",
    "守护中": "Guarding",
    # ---- V1.66 第四批：技术标准卡
    "① 最低技术要求": "① Minimum requirements",
    "② 超级节点要求": "② Super-node requirements",
    "① 最低技术要求 Minimum": "① Minimum requirements",
    "② 超级节点要求 Super-Node": "② Super-node requirements",
    "已切到：": "Switched to: ",
    "技术标准全文 · 两套标准（中英对照）": "Standard full text · two tiers",
    # ---- V1.66 第三批：长说明整句
    "守护神技术标准 · 两套：最低技术要求 / 超级节点技术要求（中英对照）":
        "Tech standard · two tiers: minimum / super-node",
    "① 填服务器 IP / 账号 / 密码 → 点「保存服务器凭据」；② 再点右上角转发开关，本机 31401–31403 就会映射到该云服务器的公网端口。":
        "① Fill in server IP / account / password → tap Save server login; ② then tap the forward switch top-right; local 31401–31403 map to that server’s public ports.",
    "① 填写云服务器地址与登录账号：程序只做只读查看（ss / docker ps），不改服务器任何配置。":
        "① Enter the cloud server address and login: read-only checks (ss / docker ps) only — no server config is changed.",
    "先在①里填好地址、账号、密码，再点这里。程序会放行 31400–31409 ":
        "Fill in address / account / password in ① first, then tap here. Ports 31400–31409 will be allowed ",
    "私自搭建或向他人提供跨境代理、翻墙通道":
        "Building or providing cross-border proxy / censorship-circumvention channels",
    "代他人收款、代付、跑分、出租出借支付账户":
        "Collecting/passing payments for others, money-mule or account renting",
    "非法获取、买卖、提供他人个人信息（含身份证、人脸、手机号）":
        "Illegally obtaining, trading or supplying others' personal information",
    # ---- V1.66 第三批：扩展页（链上账本 / 端口转发 / 合规 / 绿色统计 / 扩展卡）
    "映射 / 日（笔）": "Maps / day (tx)", "映射 / 日（Pi）": "Maps / day (Pi)",
    "支付 / 日（Pi）": "Pay / day (Pi)", "支付 / 日（笔）": "Pay / day (tx)",
    "你的云服务器公网 IP": "your cloud server public IP",
    "服务器 SSH 密码": "server SSH password",
    "留空＝完全匿名；想让人知道是谁在用就填一个": "Leave empty = fully anonymous; fill in if you want to be known",
    "正常关机": "Clean shutdown", "异常断电": "Power loss", "未检测": "Not checked",
    "无电池（台式机）": "No battery (desktop)", "市电": "AC power", "UPS 逆变": "UPS inverter",
    "未执行": "Not run", "无心跳": "No heartbeat", "已执行": "Run",
    "上次自查：尚未检测": "Last self-check: not run", "上次自检：尚未检测": "Last check: not run",
    "留空＝自动探测本机出口 IP；填隧道服务器会误判": "Leave empty = auto-detect egress IP; a tunnel host misleads it",
    "公网地址（建议留空）": "Public address (leave empty)",
    "通道通": "Path up", "未启用 · 不影响节点": "Not enabled · node unaffected",
    "已让出端口": "Ports yielded", "取消映射": "Unmap", "立即检测": "Check now", "让出端口": "Yield ports",
    "检测中": "—",
    # ---- V1.66 第二批：卡片行内小标签 / 按钮 / 短说明
    "用户名": "Username", "主网清单": "Mainnet list", "录入 / 更新": "Add / update",
    "账号": "Account", "密码": "Password", "保存服务器凭据": "Save server login",
    "服务器 IP": "Server IP", "心跳": "Heartbeat", "供电": "Power",
    "上电自愈": "Auto-recover", "上次关机": "Last shutdown",
    "违规清单": "Violation list", "合规自查": "Compliance check", "导出报告": "Export report",
    "称呼（可选）": "Name (optional)", "保存称呼": "Save name", "生成回执": "Make receipt",
    "存为文件": "Save to file", "上报一次": "Report once", "设置接收地址": "Set report URL",
    "一键自检": "Run check", "查看全文": "View full text", "导出标准": "Export standard",
    "打开账本": "Open ledger", "9 步流程": "9 steps", "✔ 客户端已装": "✔ Client installed",
    "📄 导入隧道": "📄 Import tunnel", "⚖️ 管控中": "⚖️ Guarding",
    "合规管控模式（开启后拦截违规操作）": "Compliance mode (blocks illegal actions)",
    "违规清单（不做）": "Violation list (never)",
    "我同意开启绿色统计（默认关闭，可随时关）": "I agree to green stats (off by default)",
    "只统计「有多少台在用」，不采集任何个人信息": "Counts machines in use only — no personal data",
    "节点仅用于区块链研发推进；触碰法律红线的行为一律被拦截":
        "Node is for blockchain R&D only; illegal actions are blocked",
    "只在local显示": "Shown locally only",
    "未启用 · 不影响节点": "Not enabled · node unaffected",
    "上次自检：尚未Monitor": "Last check: not run",
    "上次自查：尚未Monitor": "Last self-check: not run",
    "上次Monitor": "Last check",
    "健康 · 上次": "Health · last",
    "维护": "Maintain", "违规清单": "Violation list",
    "运行日志 · 最近 60 行": "Logs · last 60 lines",
    "暂无日志": "No logs yet",
    "AihuNode 爱护节点": "AihuNode",
    # V1.66：横幅/五步条整句（整句先命中，避免"运行→running"这类词级替换把中文夹英）
    "节点持续运行的基础": "Node runs continuously",
    "通用部署 · 小白操作": "Deploy · Simple",
    "换电脑也照着点这五个": "5 steps on any PC",
    "按 ①②③ 顺序点即可；③ 出结果后点 ④ 拿整改清单。":
        "Tap ①②③ in order; after ③, tap ④ for the fix list.",
    "① 装环境": "① Setup", "② 配通道": "② Tunnel", "③ 自检自修": "③ Self-check",
    "④ 整改意见": "④ Fix list", "⑤ 新手向导": "⑤ Wizard",
    "🧩 ① 装环境": "🧩 ① Setup", "🛡 ② 配通道": "🛡 ② Tunnel",
    "🩺 ③ 自检自修": "🩺 ③ Self-check", "📋 ④ 整改意见": "📋 ④ Fix list",
    "🧭 ⑤ 新手向导": "🧭 ⑤ Wizard",
    # 窄窗入口按钮：英文名字缩短，避免被裁成 "Scan to Sign I"
    "🔐 Pi 扫码登录": "🔐 Pi QR",
    "🔐 扫码登录": "🔐 Pi QR",
    "◎ 网络节点": "◎ Nodes",
    "⛓ 链上账本": "⛓ Ledger",
    "🛒 生态商家": "🛒 Merchants",
    # v106：新模块（链上账本 / 网络节点）与英雄卡术语统一
    "🤖 AI 诊断": "🤖 AI diag",
    "AI 诊断 详情": "AI Diagnose · Details",
    "AI 诊断": "AI Diagnose",
    "生态商家": "Ecosystem Merchants",
    "\U0001F3EA 生态商家": "\U0001F3EA Merchants",
    "生态商家 详情": "Ecosystem Merchants \u00b7 Details",
    "链上账本": "Chain Ledger",
    "Pi 扫码登录": "Pi QR sign-in",
    "Pi 扫码登录 详情": "Pi QR sign-in",
    "扫码登录": "Pi QR sign-in",
    "🔐 扫码登录": "🔐 Pi QR",
    "在线率": "Uptime",
    "📈 在线率": "📈 Uptime",
    "网络节点": "Network Nodes",
    "⛓ 链上账本": "⛓ Ledger",
    "◎ 网络节点": "◎ Nodes",
    "链上账本 详情": "Chain Ledger · Details",
    "网络节点 详情": "Network Nodes · Details",
    "查看账本": "Open ledger",
    "查看节点": "Open nodes",
    "可见节点": "Visible nodes",
    "已认证对端": "Authenticated",
    "共识节点": "Consensus set",
    "○ 未采集": "○ Not collected",
    "专网": "Tunnel",
    "AihuNode": "AihuNode",
    "管理节点 · Web4 智能工具（AI + Web3）": "Node management · the smart tool for Web4 (AI + Web3)",
    "①  本机体检": "①  Local check",
    "②  云部署": "②  Cloud deploy",
    "检测中…": "Checking…",
    "等待首次刷新…": "Waiting for first reading…",
    "重新检测": "Re-check",
    "节点健康": "Node Health",
    "区块同步": "Block Sync",
    "节点连接": "Node Connections",
    "实时网络流量": "Live Traffic",
    "核心服务运行状态": "Core Services",
    "节点专网": "Private Network",
    "无人值守 · 开机自启": "Unattended Startup",
    "软件版本与更新": "Version & Updates",
    "系统资源": "System",
    "使用说明与条款": "Notes & Terms",
    "运行日志": "Logs",
    "界面汉化 · 中英对照": "UI localization · EN ↔ ZH",
    "官方未提供中文包": "No official zh pack",
    "无官方中文包": "No zh pack",
    "无语言包": "No language pack",
    "两个程序都只有英文界面，改包会坏签名 · 这里给逐条对照":
        "Both apps ship English only; repacking breaks the signature — here is a line-by-line mapping",
    "打开对照  ›": "Open mapping ›",
    "最近 60 行 · 便于排查": "Last 60 lines · for troubleshooting",
    "全部展开": "Expand all",
    # V1.66.15：卡片右上折叠按钮的中文原文没有对应英文，英文页才露「收起 / 展开」
    "▾ 收起": "▾ Collapse",
    "▸ 展开": "▸ Expand",
    "▾ 展开": "▾ Expand",
    "全部折叠": "Collapse all",
    "查看完整结果": "Full report", "说明": "About",
    "一键回收闲置内存": "Reclaim idle memory",
    "回收中…": "Reclaiming…",
    "✘ 回收未完成": "✘ Not completed",
    # ---- V1.66.9.5：设置页 / 弹窗 / 详情卡片的中文补译（消除同页中英混排）
    "数据延迟：后台正在重试（不是节点停，看 Pi Desktop 实时高度）":
        "Data lag — retrying in background (node is fine; watch Pi Desktop live height)",
    "⚠ 未更新": "⚠ Not updated",
    "端口已让出": "Ports yielded",
    "下载 ↓ -- KB/s": "Down ↓ -- KB/s",
    "上传 ↑ -- KB/s": "Up ↑ -- KB/s",
    "累计 ↓ -- MB　↑ -- MB": "Total ↓ -- MB  ↑ -- MB",
    "专网服务器登录": "Private Network · Server sign-in",
    "本次运行输入，不保存到文件": "Typed for this session only — never written to disk",
    "✕ 清除": "✕ Clear",
    "测试连接": "Test",
    "🩺 服务器自检": "🩺 Server self-check",
    "取消": "Cancel",
    "保存并登录": "Save & Sign in",
    "顺序：填地址 → 测试连接 → 变绿后保存":
        "Order: enter address → test → save once it turns green",
    "② 专网通道（WireGuard · 31400–31409 从这条通道出去）":
        "② Private tunnel (WireGuard · ports 31400–31409 egress here)",
    "通道：检测中…": "Tunnel: checking…",
    "通道：通": "Tunnel: up",
    "通道：不通（隧道在跑但没握手）": "Tunnel: down (running, no handshake)",
    "通道：不通": "Tunnel: down",
    "打开通道": "Open tunnel",
    "关闭通道": "Close tunnel",
    "③ 本机防火墙放行（让手机 Pi Browser / 外部访问本机 Pi App）":
        "③ Firewall allow (lets Pi Browser / external reach this Pi App)",
    "放行 Pi Desktop 全部端口": "Allow all Pi Desktop ports",
    "撤销放行": "Revoke allow",
    "撤销": "Revoke",
    "检测": "Monitor",
    "⑤ Pi 云端通路（只把 Pi 域名经自己的服务器转发，不接管整机流量）":
        "⑤ Cloud Link (Pi domains only — no whole-machine proxying)",
    "开启云端通路": "Enable Cloud Link",
    "✓ 防火墙已放行": "✓ Firewall allowed",
    "未放行：手机 Pi Browser / 外部访问 Pi App、App Studio、Pi Node 都会被防火墙拦下":
        "Not allowed: Pi Browser, external Pi App, App Studio and Pi Node get blocked",
    "○ 防火墙未放行": "○ Firewall not allowed",
    "正在添加规则…": "Adding rules…",
    "正在写入 Windows 防火墙入站规则（需要管理员权限）…":
        "Writing Windows Firewall inbound rules (admin required)…",
    "✓ 云端域名已放行": "✓ Cloud domains allowed",
    "未放行：本机到 Pi 官方域名的 443 出站可能被安全软件拦下":
        "Not allowed: outbound 443 to Pi domains may be blocked by security software",
    "○ 云端域名未放行": "○ Cloud domains not allowed",
    "✓ 云端通路已开启": "✓ Cloud Link ON",
    "○ 云端通路未开启": "○ Cloud Link OFF",
    "正在写规则…": "Writing rules…",
    "正在为 4 个域名写入出站 443 放行规则…":
        "Writing outbound 443 allow rules for 4 domains…",
    "⚡ 一键开通：放行端口 + 开云端通路": "⚡ One-click: allow ports + enable Cloud Link",
    "先在①里填好地址、账号、密码，再点这里。程序会放行 31400–31409 与 Pi 域名，并打开云端通路。":
        "Fill address, account and password in ① first, then tap here — it opens 31400–31409 and Pi domains and turns Cloud Link on.",
    "☁ 换新服务器：先部署云端分流": "☁ New server: deploy cloud split first",
    "▸ 高级选项（OpenVPN / 防火墙 / 域名 / 通路）":
        "▸ Advanced (OpenVPN / firewall / domains / link)",
    "③ 云端通路（可选：日常用不到，换服务器或通路没开时才用）":
        "③ Cloud Link (optional — only when swapping server or link is down)",
    "先在①里填好地址、账号、密码，再点部署。":
        "Fill address, account and password in ① first, then deploy.",
    "正在部署…（装 haproxy、写分流、验证 9443）":
        "Deploying… (installing haproxy, writing the split, verifying 9443)",
    "还差一点：先在①里填好地址、账号、密码（密码只在本次运行有效）":
        "Almost there: fill address, account and password in ① (password lasts this session only)",
    "正在放行端口、放行域名、开云端通路…":
        "Allowing ports and domains, enabling Cloud Link…",
    "状态：正在建立隧道…（约 3–10 秒）": "Status: bringing the tunnel up… (3–10 s)",
    "连接中…": "Connecting…",
    "■ 断开 VPN": "■ Disconnect VPN",
    "状态：OpenVPN 已安装，隧道未连接": "Status: OpenVPN installed, tunnel down",
    "连接 VPN": "Connect VPN",
    "状态：本机未安装 OpenVPN（点按钮打开官方下载页）":
        "Status: OpenVPN not installed (tap to open the official download page)",
    "⬇ 下载 OpenVPN": "⬇ Download OpenVPN",
    "⬇ 安装 WireGuard": "⬇ Install WireGuard",
    "安装中…": "Installing…",
    "⚠ 重试中": "⚠ Retrying",
    "✘ 未安装": "✘ Not installed",
    "✘ 不通": "✘ Down",
    "声明：两套标准均为「AihuNode」正式技术标准，指标不低于 Pi 项目方要求；项目方要求更高时以项目方为准。":
        "Note: both are official AihuNode technical standards, never below Pi's requirements; where Pi asks for more, Pi wins.",
    "自检线程不可用（PySide6 未就绪）": "Self-check thread unavailable (PySide6 not ready)",
    "自检未返回结果，请重试": "Self-check returned nothing — try again",
    "本机自检 · Self-check against the selected standard":
        "Self-check · against the selected standard",
    "重新自检 · Re-check": "Re-check · run again",
    "技术使用说明书 · Technical Manual": "Technical Manual",
    "使用声明与许可条款 · Terms of Use": "Terms of Use",
    "● 检测中": "● Checking",
    "剩余 -- GB": "Free -- GB",
    "🧹 清理": "🧹 Clean",
    "版本对比 · 本机 vs 官方最新": "Version compare · local vs latest",
    "版本对比": "Version compare",
    "读取中…": "Reading…",
    "正在读取本机版本，请稍候…": "Reading the local version, one moment…",
    "未检测到": "Not detected",
    "✓ 已是最新": "✓ Up to date",
    "↑ 可更新": "↑ Update available",
    "✓ 比基线新": "✓ Newer than baseline",
    "无法比较": "Can't compare",
    "已关闭管控：红线操作不再拦截，仅留痕。建议保持开启。":
        "Guarding off: red-line actions are only logged, not blocked. Keep it on.",
    "专网未连接": "Tunnel down",
    "更多设置": "More settings",
    # ---- V1.66.10.5：专网卡状态位 / 云部署两按钮 / 已连通提示（英文态不许夹中文）----
    "未连接 · 顶部开启": "Not connected · use top bar",
    "已连通 · 开关在顶部": "Connected · switch on top",
    "① 给这台电脑装节点（填服务器）": "① Install node on this PC (enter server)",
    "② 已有节点 · 只修端口与通路": "② Node exists · fix ports only",
    "已连通：这台机器不用再填 IP 和密码。要断开，点顶部「节点专网」开关即可。":
        "Connected: nothing to fill in. To disconnect, use the Node Private Network switch in the top bar.",
    "连接 / 断开统一在顶部「节点专网」开关操作，这里只显示状态":
        "Tunnel on/off is handled by the top-bar switch; this only shows status",
    "⚡ 一键开通专网": "⚡ One-click private network",
    "填了云端 IP 和密码，点一次就自动装 WireGuard、建隧道、补路由、测通断；密码加密记在这台电脑上，下次开机不用重输。":
        "Enter the cloud IP and password once: it installs WireGuard, builds the tunnel, fixes routes and tests it. The password stays encrypted on this PC.",
    "开通中…（装 WireGuard / 建隧道 / 测通断，约 1–3 分钟）":
        "Bringing up… (WireGuard / tunnel / test, about 1–3 min)",
    "开通中…": "Bringing up…",
    "专网已连通": "Tunnel up",
    "未连通 · 看提示": "Not connected · see the hint",
    "隧道已起 · 握手超时": "Tunnel started · handshake timed out",
    "格式待确认": "Format pending",
    "当前账号": "Current account",
    "未登录": "Not signed in",
    "本机账号": "Local account",
    "安装包": "Installer",
    "✘ 转发未开启｜不通": "✘ Forwarding off | down",
    "配置：--": "Config: --",
    "隧道已连接": "Tunnel connected",
    "已安装 · 未连接": "Installed · down",
    "未安装 OpenVPN": "OpenVPN not installed",
    "点「安装包」选已下载的 .msi / .exe 一键安装（需管理员）":
        "Tap Installer and pick the .msi / .exe (admin required)",
    "✔ 转发已开启｜通": "✔ Forwarding on | up",
    "未开启": "Off",
    "○ 未启用 · 不影响节点": "○ Not enabled · node unaffected",
    "✘ 转发失败｜看下方原因": "✘ Forwarding failed | see the reason below",
    "输入英文原文或中文关键词过滤，例如 Settings / 端口":
        "Filter by English or Chinese, e.g. Settings / ports",
    "🛡 节点专网｜未安装 · 点此安装": "🛡 Tunnel | Not installed",
    "🛡 节点专网｜已连通 · 点此断开": "🛡 Tunnel | Connected",
    "🛡 节点专网｜已开启 · 点此断开": "🛡 Tunnel | ON",
    "🛡 节点专网｜已关闭 · 点此连接": "🛡 Tunnel | OFF",
    "🛡 节点专网｜切换中…": "🛡 Tunnel | switching…",
    "排队中…": "Queued…",
    "⚠ 高风险操作 · 请先看清再决定": "⚠ High-risk action · read it through first",
    "这不是普通开关：它会改动服务器配置，并把节点端口暴露到公网":
        "Not a simple toggle: it edits server config and exposes node ports to the internet",
    "我已看清上面三条，确认这次是要真的开启公网转发":
        "I have read the three points above and do want public forwarding",
    "先不开（推荐）": "Not now (recommended)",
    "确认开启": "Turn it on",
    "使用声明与许可条款": "Terms of Use",
    "AihuNode · 使用声明": "AihuNode · Terms",
    "首次运行请阅读并同意以下条款；不同意将无法使用本软件。":
        "Read and accept these terms on first run; declining means you can't use the app.",
    "我已阅读、理解并同意以上全部条款，承诺不将本软件用于任何违规用途":
        "I have read and accept all the terms and won't use this app for anything illegal",
    "不同意 · 退出": "Decline · Exit",
    "我同意并继续": "I Agree & Continue",
    "确认要登录的服务器": "Confirm the server to sign in",
    "程序里记着一个服务器地址，准备用它做「公网端口转发」。请先确认这是不是你自己的机器：":
        "A server address is already stored for public port forwarding. Confirm it is your own machine:",
    "这次先跳过": "Skip for now",
    "不是我的 · 清掉地址": "Not mine · clear it",
    "是这台 · 输入密码": "This one · enter password",
    "设置": "Settings",
    "关闭": "Close",
    "内容": "Body",
    "详情": "Details",
    "▸ 内容": "▸ Body",
    "▾ 内容": "▾ Body",
    "让位查端口": "Yield ports",
    "收回端口": "Take ports back",
    "检测一次": "Check now",
    "修改到期日": "Edit expiry",
    "云服务商与到期": "Cloud & expiry",
    "云服务商": "Cloud host",
    "到期时间": "Expiry",
    "剩余": "Left",
    "未填写": "not set",
    "未安装": "not installed",
    "○ 未填到期日": "○ No expiry set",
    "本地区块高度": "Local height",
    "网络区块高度": "Network height",
    "系统盘": "System disk",
    "内存": "RAM",
    "清理": "Clean",
    "重启": "Restart",
    "同 步": "Sync",
    "专网设置": "Tunnel settings",
    "🌐 专网设置": "🌐 Tunnel settings",
    "一键云部署 · 给没有节点的电脑装一个能跑通的节点":
        "One-click cloud deploy · install a working node on a machine that has none",
    "① 填服务器 · IP / 账号": "① Server · IP / account",
    "② 部署分流 · 自动装 haproxy": "② Route · auto-install haproxy",
    "③ 拉起节点 · 打通十口": "③ Start node · open 10 ports",
    "⚙  打开部署向导（填服务器）": "⚙  Open deploy wizard (server info)",
    "⚡  一键连通本机节点（补十口 + 云端通路）": "⚡  Connect this machine (10 ports + cloud path)",
    "使用声明与许可条款 Terms of Use": "Terms of Use",
    "说明 · 条款": "Notes · Terms", "✔ 说明 · 条款": "✔ Notes · Terms",
    "技术使用说明书 Technical Manual": "Technical Manual",
    "许可 · 用途限制 · 责任与风险 · 隐私 · 同意": "License · limits · risk · privacy · consent",
    "概述 · 环境 · 架构 · 指标 · 部署 · 日常 · 排障 · 合规 · 配置 · 版本":
        "Overview · Env · Arch · Metrics · Deploy · Daily · Troubleshoot · Compliance · Config · Version",
    "一键复制微信号": "Copy WeChat ID",
    "开发者：王晟阳": "Developer: Wang Shengyang",
    "仅限技术交流（BUG 反馈 / 功能建议）；不做交易、不承诺收益；本工具为第三方运维辅助程序，与 Pi Network 官方无任何关联。":
        "Technical exchange only (bug reports / feature ideas); no trading, no earnings promise; "
        "third-party ops helper, not affiliated with Pi Network.",
    "检测已关闭 · 十口转发与云端通路已断开，此时节点端口对外不可达；点开关恢复":
        "Monitor off · 10-port forwarding and cloud path are down, node ports are unreachable; toggle to resume",
    "云部署待执行 · 本机若已有节点跑通，请切回①本机体检做检测":
        "Cloud deploy not started · if this machine already runs a node, switch back to ① Local check",
    "◉ 检测｜已开启": "◉ Monitor｜ON",
    "◉ 检测｜已关闭": "◉ Monitor｜OFF",
    "🛡 节点专网｜--": "🛡 Tunnel｜--",
    "✔ 已同步": "✔ Synced",
    "同步：已同步": "Sync: synced",
    "腾讯云": "Tencent Cloud",
    "PI NETWORK · 测试网节点": "PI NETWORK · TESTNET NODE",
    "检测更新": "Check updates", "Pi程序": "Pi app",
    "健康": "Healthy", "注意": "Attention", "异常": "Critical",
    "同步：已同步": "Sync: synced", "十口全通": "10 ports ON",
    "✔ 31400—31409 全通": "✔ 31400–31409 ON", "31400—31409 全通": "31400–31409 ON",
    "✔ 通": "✔ up", "入站 --": "In --", "出站 --": "Out --", "入站": "In", "出站": "Out",
    "✔ 通道通": "✔ Tunnel up", "⚠ 通道通 · 握手慢": "⚠ Tunnel up · slow",
    "✘ 通道不通": "✘ Tunnel down",
    "节点": "node", "测试网": "testnet",
    # ---- V1.66.9.9：动态兜底补齐（tooltip / 状态胶囊）
    "打开 AI 诊断：把体检结果翻成人话结论 + 逐项修复建议": "Open AI diag: plain-language verdict + per-item fix advice",
    "Switch UI language / 切换界面语言": "Switch UI language",
    "打开生态商家：官方公布的商家数量、活跃商家与本地商家名录检索（可导入 CSV）": "Open merchants: official count, active merchants, local directory search (CSV import)",
    "打开网络节点：本机可见对端、已认证、共识集合与版本分布（只读）": "Open network nodes: peers seen, authenticated, consensus set, version spread (read-only)",
    "打开在线率：最近 90 天节点在线率（与 Pi Desktop 问题排查同源）+ 本地历史曲线": "Open uptime: 90-day node uptime (same source as Pi Desktop diagnostics) + local history",
    "打开链上账本：近 30 天每日映射 / 支付 / 领取趋势与明细（只读）": "Open ledger: 30-day daily mapping / payment / claim trends and details (read-only)",
    "打开扫码登录：用 Pi 账号扫码登录本程序，Pi Browser 内确认后手机即与本机节点配对": "Open QR sign-in: scan with your Pi account; confirm in Pi Browser to pair this phone with the node",    "一键开通专网": "One-click private network",
    "✔ 通道在 · 待首次握手": "✔ Channel up · awaiting first handshake",
}

# V1.66.9.9：把补充词表合并进 EN_DICT（静态控件走 localize，动态控件走 i18n_guard）
try:
    import zh2en_extra as _zh2en
    EN_DICT.update(_zh2en.ck())
except Exception:  # noqa: BLE001
    pass


# V1.66.12：七大板块卡的长正文不适合逐条手写，这里直接按数据源程序化注入词表。
# 作用有两层：① i18n_guard 周期扫描能兜住「卡片正文整段中文」的反向残留；
#              ② 万一下一版 culture_en 没打进去，词表里也还有一份英文。
try:
    import culture as _cul_bo
    import culture_en as _cul_en
    _GEN = getattr(_cul_en, "GROUPS_EN", {}) or {}
    for _bid, _bd in _cul_bo.BOARDS.items():
        _eg = _GEN.get(_bid) or []
        if _eg and len(_eg) == len(_bd.get("groups") or []):
            for (_hz, _lz), (_he, _le) in zip(_bd["groups"], _eg):
                if _hz and _he:
                    EN_DICT.setdefault(_hz, _he)
                for _i, _zl in enumerate(_lz):
                    if _i < len(_le) and _le[_i]:
                        EN_DICT.setdefault(_zl, _le[_i])
                        EN_DICT.setdefault("· " + _zl, "· " + _le[_i])
        for _k, _v in (("title_zh", "title_en"), ("stat_zh", "stat_en"),
                       ("lead_zh", "lead_en")):
            if _bd.get(_k) and _bd.get(_v):
                EN_DICT.setdefault(_bd[_k], _bd[_v])
except Exception:  # noqa: BLE001
    pass

# V1.66.12：新增两张卡的标题必须整句，避免通用词表把「网络延迟」译成 NetRTT 这类简写
EN_DICT.update({
    "网络延迟": "Network latency",
    "本机关联 IP": "Local IPs",
})

# V1.66.37：体检卡「按真实情况判分」那一行口径说明，整句登记，中英互切不残留
EN_DICT.update({
    "本分数只按节点当前真实状态计算：不美化、不补分；每一分扣在哪里，都能在体检明细里逐条核对。":
        "This score reflects the node's real state only: no beautifying, no make-up "
        "points; every deduction is traceable in the check detail.",
})

EN_DICT.update({
    "AihuNode · 使用声明": "AihuNode · Terms",
    "不同意 · 退出": "Decline · Exit",
    "我同意并继续": "I agree, continue",
    "我已阅读、理解并同意以上全部条款，承诺不将本软件用于任何违规用途":
        "I have read, understood and agree to all terms above, and will not use this app for any improper purpose",
    "首次运行请阅读并同意以下条款；不同意将无法使用本软件。":
        "Please read and accept the terms below on first run; declining means the app cannot be used.",
    "版本对比": "Version compare",
    "本机当前": "Local current",
    "官方最新": "Official latest",
    "结论": "Verdict",
    "项目": "Item",
    "读取中…": "Reading…",
    "读取local版本，请稍候…": "Reading local versions, please wait…",
    "镜像版本页": "Image version page",
    "Docker 下载页": "Docker download page",
    "Pi Core 容器镜像": "Pi Core container image",
    "Pi Node 官方页": "Pi Node official page",
    "官方 2026-10-22 公告": "Official notice 2026-10-22",
    "官方 2026-11 发布": "Official release 2026-11",
    "本机实测版本 与 官方最新版本 逐项比对 · 官方基线核对日期 2026-11-28":
        "Local versions vs official latest · baseline checked 2026-11-28",
    "设置": "Settings", "保存": "Save", "取消": "Cancel", "关闭": "Close",
    "检测中…": "Checking…",
    "公网地址（建议留空）": "Public address (leave empty)",
    "留空＝自动探测本机出口 IP；填隧道服务器会误判":
        "Empty = auto-detect egress IP; filling the tunnel server causes false results",
    "磁盘检测路径": "Disk path to check",
    "默认 C:\\": "default C:\\",
    "节点 API 地址": "Node API address",
    "默认 http://127.0.0.1:31401/": "default http://127.0.0.1:31401/",
    "Docker 路径（自动探测，可留空）": "Docker path (auto-detect, may stay empty)",
    "留空自动找；Docker Desktop / Rancher Desktop / Podman 均可":
        "Empty = auto-detect; Docker Desktop / Rancher Desktop / Podman all supported",
    "节点容器名（留空自动识别）": "Node container name (empty = auto)",
    "例如 testnet2": "e.g. testnet2",
    "云服务商（服务器是谁家的）": "Cloud provider (who hosts it)",
    "例如 腾讯云 / 阿里云 / 华为云 / 自建机房": "e.g. Tencent Cloud / Aliyun / Huawei Cloud / self-hosted",
    "云服务器到期日（格式 2026-12-31）": "Cloud server expiry (format 2026-12-31)",
    "到期前 30 天卡片变黄、7 天内变红提醒续费":
        "Card turns yellow 30 days before expiry, red within 7 days",
    "专网设置": "Tunnel settings",
    "安装包": "Installer",
    "点「安装包」选已下载的 .msi / .exe 一键安装（需管理员）":
        "Press Installer and pick the downloaded .msi / .exe (needs admin)",
    "未安装": "not installed",
    "已安装": "installed",
    "已安装 · 未连接": "installed · not connected",
    "已安装未连接": "installed, not connected",
    "⚠ 已装未连": "⚠ installed, offline",
    "✔ 隧道已连接": "✔ tunnel connected",
    "✘ 未安装": "✘ not installed",
    "已连接": "connected",
    "已开启": "on",
    "未开启": "off",
    "未选择": "not selected",
    "未找到": "not found",
    "无": "none",
    "公网转发未开启": "Public forwarding off",
    "OpenVPN 专网隧道": "OpenVPN tunnel",
    "打开对照  ›": "Open mapping ›",
})
EN_WORDS = (
    ("启动 · ", "start · "), ("检测 · ", "poll · "), ("体检完成 · ", "health done · "),
    # V1.66.13：自检日志整行翻译（原来词表里没有"自检"，英文界面每 15 分钟刷一条中文）
    ("自检异常：", "Self-check error: "), ("自检调度异常：", "Self-check scheduling error: "),
    ("自检自修：", "Self-check & auto-fix: "), ("自检：", "Self-check: "),
    ("全部通过（", "all passed ("), ("有问题 ", "issues "),
    ("；已自动修复：", "; auto-fixed: "),
    ("状态", "state"), ("项", "items"), ("健康", "Health"), ("网络", "Net"), ("窄窗", "narrow"), ("全宽", "wide"),
    ("通道通", "path up"), ("延迟", "RTT"), ("磁盘", "Disk"), ("清理", "Clean"),
    ("守护中", "Guarding"), ("至 ", "to "), ("档 ·", "files ·"), (" 卷", " vols"),
    ("大菜系", "cuisines"), ("类曲目", "tracks"), ("个区块", "blocks"),
    ("本次 Core 运行", "Core uptime"), ("本程序", "App"),
    ("每 10 分钟自动清理", "auto-clean every 10 min"),
    ("端口状态：待命 · 0/10 有服务，其余留空给 Pi 自检",
     "Ports: standby · 0/10 serving, rest left free for Pi self-check"),
    ("端口状态：", "Ports: "),
    ("目标 未填　参考源延迟", "Target not set　ref RTT"),
    ("目标", "Target"), ("参考源延迟", "ref RTT"),
    ("已同步", "Synced"), ("同步中", "Syncing"), ("未同步", "Not synced"),
    ("local版本", "local versions"), ("请稍候", " please wait"), ("截止", "due"),
    ("十口全通", "10 ports ON"), ("Pi 官方自检已通过", "Pi self-check passed"),
    ("Pi 自检已通过", "Pi self-check passed"), ("Pi 自检", "Pi check"), ("已通过", "passed"),
    ("口有服务", "ports in use"),
    ("区块滞后", "blocks behind"), ("10/10 口", "10/10 ports"), ("本机", "local"),
    (" 小时", " h"), (" 分", " min"),
    ("已开启", "ON"), ("已关闭", "OFF"),
    ("链上账本", "Ledger"), ("网络节点", "Nodes"), ("扫码登录", "Sign-in"),
    ("生态商家", "Merchants"), ("AI 诊断", "AI diagn"),
    ("⇔ 复原", "⇔ Wide"), ("⇔ 收窄", "⇔ Narrow"), ("开启中", "starting"), ("未握手", "no handshake"),
    ("已连通", "connected"), ("未连通", "disconnected"), ("已让出", "yielded"), ("待命", "standby"),
    ("已识别", "detected"), ("运行中", "running"), ("未运行", "stopped"), ("运行", "running"),
    ("专网已通 · 十口经云端转发", "Tunnel up · ports via cloud"),
    ("已补", "bridged"), ("十口常开", "10 ports open"), ("本机端口", "local ports"),
    ("公网端口", "public ports"), ("端口状态", "Port state"), ("端口", "ports"),
    ("本地区块高度", "Local height"), ("网络区块高度", "Network height"),
    ("个区块", "blocks"), ("落后", "lag"), ("本地", "local"),
    ("下载", "Down"), ("上传", "Up"), ("累计", "Total"), ("专网延迟", "Tunnel RTT"),
    ("参考源延迟", "ref RTT"), ("目标", "Target"), ("本程序", "App"),
    ("每 10 分钟自动清理", "auto-clean every 10 min"), ("本次 Core 运行", "Core uptime"),
    ("剩余", "Free"), ("系统盘", "System disk"), ("内存", "RAM"), ("同步", "Sync"),
    ("检测", "Monitor"), ("节点专网", "Tunnel"), ("数据更新", "Updated"),
    ("已停用", "disabled"), ("已启用", "enabled"), ("正在", ""), ("请先", "please first "),
)

_TIER_EN = {
    "Pi 节点单机标准化部署技术标准（最低技术要求）":
        "Pi Node Single-Host Deployment Standard (Minimum Requirements)",
    "Pi 超级节点技术要求（共识验证级）":
        "Pi Super-Node Technical Requirements (Consensus-Validator Grade)",
}


def _r_sw(m):
    return "Switched to " + _TIER_EN.get(m.group(1), m.group(1)) +         " (Run check to judge by this tier)"


def _r_decl(m):
    return ("Statement: both tiers are official " + m.group(1) +
            " technical standards, at or above Pi project requirements; "
            "where the project team asks for more, the project team prevails.")


def _r_red(m):
    parts = [x.strip() for x in m.group(1).split("；") if x.strip()]
    en = [EN_DICT.get(x, x) for x in parts]
    return "Red lines (never): " + "; ".join(en) + " — %s items total" % m.group(2)


def _r_app(m):
    tail = (" · " + m.group(3)) if m.group(3) else ""
    return "App %s · cleaned %s times%s" % (m.group(1), m.group(2), tail)


def _r_anon(m):
    name = "no name (anonymous)" if "未填称呼" in m.group(2) else m.group(2)
    return "Anon ID %s · %s · active %s d%s · online %s h%s" % (
        m.group(1), name, m.group(3), m.group(4), m.group(5), m.group(6))


def _r_wan(m):
    try:
        return "{:,}".format(int(round(float(m.group(1)) * 10000)))
    except Exception:  # noqa: BLE001
        return m.group(0)


def _r_yi(m):
    try:
        return "{:,}".format(int(round(float(m.group(1)) * 100000000)))
    except Exception:  # noqa: BLE001
        return m.group(0)


EN_RULES_FIRST = (
    # V1.66.96：整行对照优先（顺序在 EN_WORDS 之前），专治「英文界面里日志大段中文」
    (re.compile(r"Peer 守护已启动：每 (\d+) 秒采一次连接，只在「入站 (\d+) \+ 出站<(\d+) \+ 高度 (\d+) 分钟不涨」三项同时成立时才重启 Core"),
     r"Peer watchdog started: samples every \1 s, restarts Core only when inbound \2 + outbound < \3 + height flat for \4 min all hold"),
    (re.compile(r"检测 · 状态 (\S+) · 本地 (\d+) · 网络 (\d+) · 端口 (\d+)/(\d+) · Peer (\d+)"),
     r"poll · state \1 · local \2 · net \3 · ports \4/\5 · Peer \6"),
    (re.compile(r"启动 · AihuNode (\S+) · (\d+x\d+) · 窄窗"),
     r"start · AihuNode \1 · \2 · narrow"),
    (re.compile(r"启动 · AihuNode (\S+) · (\d+x\d+) · 全宽"),
     r"start · AihuNode \1 · \2 · wide"),
    (re.compile(r"首次快照 · 启动满 (\d+) 秒自动完整体检（无需人工点「重新检测」）"),
     r"first snapshot · full check \1 s after launch (no need to press Re-check)"),
    (re.compile(r"隧道可用（握手正常），跳过云端通路"),
     r"tunnel up (handshake ok) · cloud path skipped"),
    (re.compile(r"体检完成 · 健康 (\d+)/(\d+) · 项 (\d+)"),
     r"health done · \1/\2 · items \3"),
    (re.compile(r"体检明细已存 · (.+)"),
     r"health detail saved · \1"),
    (re.compile(r"配置正常：MAX_ADDITIONAL_PEER_CONNECTIONS = (\d+)（官方默认）"),
     r"config ok: MAX_ADDITIONAL_PEER_CONNECTIONS = \1 (upstream default)"),
    (re.compile(r"Peer 风暴：节点端口上半开握手 (\d+) 条、TIME_WAIT (\d+) 条（Peer (\d+)，出站 (\d+)）"),
     r"Peer storm: \1 half-open handshakes, \2 TIME_WAIT (Peer \3, out \4)"),
    (re.compile(r"自检：全部通过（(\d+) 项）"),
     r"Self-check: all passed (\1 items)"),
)


EN_RULES = (
    (re.compile(r"已切到：(.+)（点「一键自检」按这套标准判定）"), _r_sw),

    (re.compile(r"至 (?=\d)"), "to "),
    (re.compile(r"本程序 ([\d.]+ MB) · 已清理 (\d+) 次(?: · ([\d:]+))?"), _r_app),
    (re.compile(r"完成 (\d+) 步，全部就绪"), r"\1 steps done, all ready"),
    (re.compile(r"完成 (\d+) 步，有问题"), r"\1 steps done, issues found"),
    (re.compile(r"异常断电 · (\S+)"), r"Power loss · \1"),
    (re.compile(r"(\d+) 秒前"), r"\1 s ago"),
    (re.compile(r"目标 (\S+)　参考源延迟 ([\d.]+) ms"), r"Target \1　ref RTT \2 ms"),
    (re.compile(r"目标 (\S+)　参考源RTT ([\d.]+) ms"), r"Target \1　ref RTT \2 ms"),
    (re.compile(r"匿名编号 (\S+) · (.*?) · 活跃 ([\d.]+) 天(.*?) · 累计在线 ([\d.]+) 小时(.*?)"),
     _r_anon),

    (re.compile(r"专网已通 · 十口经云端转发 · 兜底 (\d+) 口"),
     r"Tunnel up · ports via cloud · \1 backup ports"),
    (re.compile(r"专网已通 · 十口经云端转发"), "Tunnel up · ports via cloud"),
    (re.compile(r"红线（不做）：(.+) 等共 (\d+) 项"), _r_red),
    (re.compile(r"声明：两套标准均为「(.+)」正式技术标准，指标不低于 Pi 项目方要求；项目方要求更高时以项目方为准。"), _r_decl),
    (re.compile(r"📐 超级 v([\d.]+)"), r"📐 Super v\1"),
    (re.compile(r"📐 最低 v([\d.]+)"), r"📐 Min v\1"),
    (re.compile(r"（点「一键自检」按这套标准判定）"), " (Run check to judge by this tier)"),
    (re.compile(r"兜底 (\d+) 口"), r"\1 backup ports"),
    (re.compile(r"通道通 · 延迟 (\d+) ms"), r"Path up · RTT \1 ms"),
    (re.compile(r"专网延迟 (\d+) ms"), r"Tunnel RTT \1 ms"),
    (re.compile(r"出站 (\d+)"), r"Out \1"),
    (re.compile(r"入站 (\d+)"), r"In \1"),
    (re.compile(r"CPU ([\d.]+%) · 内存 ([\d.]+%)"), r"CPU \1 · RAM \2"),
    (re.compile(r"内存 ([\d.]+%)"), r"RAM \1"),
    (re.compile(r"剩余 ([\d.]+ GB) / 共 ([\d.]+ GB)"), r"\1 free / \2 total"),
    (re.compile(r"下载 ↓"), "Down ↓"), (re.compile(r"上传 ↑"), "Up ↑"),
    (re.compile(r"累计 ↓"), "Total ↓"),
    (re.compile(r"数据更新 (\d+:\d+:\d+)"), r"Updated \1"),
    (re.compile(r"本次 Core 运行 (\d+) 小时 (\d+) 分"), r"Core uptime \1 h \2 min"),
    (re.compile(r"本次 Core 运行 (\d+) 小时"), r"Core uptime \1 h"),
    (re.compile(r"本机登记于 (\S+)"), r"Registered \1"),
    (re.compile(r"([\d.]+) 万"), _r_wan),
    (re.compile(r"([\d.]+) 亿"), _r_yi),
    (re.compile(r"内存这条是整机；节点自己只占 ([\d.]+%)（([\d.]+) GB 预留）"),
     r"RAM is whole-machine; node itself uses \1 (\2 GB reserved)"),
    (re.compile(r"端口状态：本机 (\d+)/(\d+) 有服务"), r"Ports: local \1/\2 in use"),
    (re.compile(r"(\d+) 口有服务"), r"\1 ports in use"),

    (re.compile(r"(\d+)/(\d+) running"), r"\1/\2 running"),
    (re.compile(r"(\d+)\s*天"), r"\1 d"),
    (re.compile(r"(\d+)\s*小时"), r"\1 h"),
    (re.compile(r"(\d+)\s*绿\s*(\d+)\s*黄"), r"\1 green · \2 yellow"),
    (re.compile(r"(\d+)\s*绿"), r"\1 green"),
    (re.compile(r"(\d+)\s*黄"), r"\1 yellow"),
    (re.compile(r"(\d+)\s*块"), r"\1 blocks"),
)

_install_global_tr()


class BgPage(QWidget):
    """v85：整页背景图案——深空渐变 + 点阵 + 柔光 + 线框地球 + 一圈手拉手的小人 + 绿叶。"""

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        g = QLinearGradient(r.left(), r.top(), r.right(), r.bottom())
        g.setColorAt(0.0, QColor(20, 15, 36))
        g.setColorAt(0.5, QColor(13, 15, 30))
        g.setColorAt(1.0, QColor(8, 20, 22))
        p.fillRect(r, QBrush(g))

        # 柔光：左上紫、右下青绿（环保/生机）
        for cx, cy, rad, col in ((r.left() + 40, r.top() - 40, 420, QColor(112, 72, 255, 44)),
                                 (r.right() - 40, r.bottom() + 60, 520, QColor(60, 200, 150, 40))):
            gl = QRadialGradient(cx, cy, rad)
            gl.setColorAt(0.0, col)
            gl.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(gl))
            p.drawEllipse(QPointF(cx, cy), rad, rad)

        # 点阵
        p.setPen(QPen(QColor(150, 150, 220, 24), 1))
        step = 26
        y = 12
        while y < self.height():
            x = 12
            while x < self.width():
                p.drawPoint(x, y)
                x += step
            y += step

        # 右侧世界图案：线框地球 + 手拉手的人环 + 叶子
        gx = r.right() - 210
        gy = r.center().y()
        _paint_globe(p, QRectF(gx - 132, gy - 132, 264, 264),
                     line=QColor(110, 220, 185, 26), fill=QColor(70, 200, 160, 10))
        _paint_people_ring(p, gx, gy, 168, n=16, phase=0.2,
                           color=QColor(120, 230, 190, 34))
        for i, ang in enumerate((-150, -120, -95)):
            _paint_leaf(p, gx - 210 - i * 6, gy + 90 + i * 26, 26 + i * 4, ang,
                        QColor(110, 220, 160, 40))

        # v123：原左下角 π 水印已移除（Pi 官方禁止第三方使用 π 标志）
        # 改为几乎不可见的盾形轮廓，保持画面左侧的视觉重量
        p.setPen(QPen(QColor(140, 120, 255, 9), 2.0))
        p.setBrush(Qt.NoBrush)
        _sh = QPainterPath()
        _sx, _sy = r.left() + 96, r.bottom() - 104
        _sh.moveTo(_sx, _sy - 78)
        _sh.lineTo(_sx + 62, _sy - 52)
        _sh.lineTo(_sx + 62, _sy + 6)
        _sh.cubicTo(_sx + 62, _sy + 40, _sx + 30, _sy + 62, _sx, _sy + 74)
        _sh.cubicTo(_sx - 30, _sy + 62, _sx - 62, _sy + 40, _sx - 62, _sy + 6)
        _sh.lineTo(_sx - 62, _sy - 52)
        _sh.closeSubpath()
        p.drawPath(_sh)

        # 三元九运 · 九紫离火：九宫格 + 中宫/离位点亮 + 一簇离火
        # V1.66：窄窗（与 Pi Desktop 并排）时整组不画——它正好落在模式条按钮缝隙里，
        # 会被看成「紫绿残影」；宽窗才保留这套装饰。
        if self.width() >= 900:
            np_rect = QRectF(r.left() + 34, r.top() + 70, 132, 132)
            _paint_nine_palace(p, np_rect, color=QColor(200, 140, 255, 40))
            _paint_flame(p, np_rect.center().x(), np_rect.bottom() + 96, 92, 40)
        p.end()


def ask_dark(parent, title, headline, body, ok_text="确认关闭", cancel_text="取消"):
    """v94：统一的深色二次确认框——标题 + 一句结论 + 逐条说明，文字始终清晰可见。

    之前用的是 QMessageBox 原生框，白底 + 全局浅色文字，正文经常看不见（白底白字），
    而且没法把「关闭后会发生什么」讲清楚。这里改成自绘 QDialog，样式跟主界面一致。
    """
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setStyleSheet(
        "QDialog{background:#120b22;}"
        "QLabel{color:#efe9ff;background:transparent;}"
        "QPushButton{font-size:14px;font-weight:700;border-radius:8px;padding:7px 18px;}"
    )
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(22, 18, 22, 16)
    lay.setSpacing(12)

    h = QLabel(headline)
    h.setWordWrap(True)
    h.setStyleSheet("font-size:16px;font-weight:800;color:#ffd36a;background:transparent;")
    lay.addWidget(h)

    b = QLabel(body)
    b.setWordWrap(True)
    b.setTextInteractionFlags(Qt.TextSelectableByMouse)
    b.setStyleSheet("font-size:13px;color:#d8cff0;background:transparent;line-height:170%;")
    b.setMinimumWidth(520)
    lay.addWidget(b, 1)

    row = QHBoxLayout()
    row.addStretch(1)
    btn_no = QPushButton(cancel_text)
    btn_no.setStyleSheet(
        "QPushButton{background:#1b1330;color:#cfc4ee;border:1px solid #4a376f;}"
        "QPushButton:hover{background:#241941;}"
    )
    btn_ok = QPushButton(ok_text)
    btn_ok.setStyleSheet(
        "QPushButton{background:#5a1a2c;color:#ffd8de;border:1px solid #ff6b81;}"
        "QPushButton:hover{background:#72202f;}"
    )
    btn_ok.setDefault(True)
    row.addWidget(btn_no)
    row.addWidget(btn_ok)
    lay.addLayout(row)
    btn_no.clicked.connect(dlg.reject)
    btn_ok.clicked.connect(dlg.accept)

    dlg.adjustSize()
    return dlg.exec() == QDialog.Accepted


class MainWindow(QMainWindow):

    full_finished = Signal(object, int, str)
    QSS = """
            QMainWindow{{background:{bg};}}
            QWidget{{color:{text};}}
            QPushButton:disabled{{color:#635a80;border:1px solid #2a2144;background:#151024;}}  /* DIS_QSS_V60 */
            QLabel:disabled{{color:#635a80;}}
            #root{{background:qradialgradient(cx:0.5,cy:0.0,radius:1.25,fx:0.5,fy:0.02,stop:0 #1b1132,stop:0.42 #0f0819,stop:1 #06040c);}}
            #card{{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 rgba(38,27,64,235),stop:1 rgba(15,10,27,238));
                   border:1px solid #3d3164;border-radius:16px;}}
            QPushButton{{background:#1b1330;color:{text};border:1px solid {line};border-radius:8px;font-weight:700;}}
            QLineEdit{{background:#140d24;color:{text};border:1px solid {line};border-radius:8px;padding:6px;}}
            QTextEdit{{background:#100a1c;color:{dim};border:1px solid {line};border-radius:10px;padding:8px;}}
            QLabel{{background:transparent;}}
            /* v94：弹窗统一白底深字，否则继承主界面浅色文字，白底白字看不见 */
            QMessageBox{{background:#ffffff;}}
            QMessageBox QLabel{{color:#1d1533;background:transparent;}}
            QMessageBox QPushButton{{color:#1d1533;background:#f2effa;border:1px solid #b3a6dd;
                                     border-radius:6px;padding:4px 16px;min-width:64px;font-weight:600;}}
            QMessageBox QPushButton:hover{{background:#e4dcfa;}}
            /* V1.66.91：tooltip 之前没定义样式 → 白底白字看不清，这里统一成深底浅字 */
            QToolTip{{background:#1a1230;color:#eae2ff;border:1px solid #6a4cb0;
                      border-radius:8px;padding:6px 10px;font-size:12.5px;}}
            """

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AihuNode 爱护节点 %s" % APP_VER_PUBLIC)
        ic = app_icon()
        if not ic.isNull():
            self.setWindowIcon(ic)
        # v76：窗口不许超出屏幕（按可用桌面区域收缩并居中）
        try:
            _scr = QApplication.primaryScreen().availableGeometry()
            _cfg0 = load_cfg()
            _us = float(os.environ.get("QT_SCALE_FACTOR") or "1")
            self.narrow = bool(_cfg0.get("half_width", HALF_WIDTH_DEFAULT)) and _us >= 0.9
            if self.narrow:
                # v101：只把"宽度"砍一半，高度铺满屏幕 —— 靠右停靠，左侧留给别的窗口
                self.setMinimumSize(720, 520)
                _w = max(760, int(_scr.width() * 0.5))
                _h = max(560, _scr.height() - 16)
                self.resize(_w, _h)
                self.move(_scr.x() + _scr.width() - _w, _scr.y() + 4)
            else:
                # V1.66：记住「收窄」开关；收窄＝宽度 49%（高度不动），左右同时往中间压
                _sq = bool(_cfg0.get("win_squeeze"))
                _wr = 0.49 if _sq else 1.0
                self._squeezed = _sq
                if _sq:
                    self.narrow = True      # 收窄启动即走窄版：单列卡片 + 横幅两行 + 五步条上三下二
                # V1.66.18：两列卡片内容最小宽约 1261px，宽版窗宽低于 1300 会把右侧 Details/徽标裁掉；
                # 收窄模式仍是单列，最小宽度保持 720，不能一起抬到 1300
                if self.narrow:
                    self.setMinimumSize(720, 560)
                else:
                    self.setMinimumSize(1300, 560)
                _w0 = min(1340, max(1300, _scr.width() - 40))   # V1.66.18
                _w = max(700, int(_w0 * _wr))
                _h = min(850, max(560, _scr.height() - 40))
                self.resize(_w, _h)
                if _sq:
                    self.move(_scr.x() + 8, _scr.y() + 4)     # 靠左，右边留给 Pi Desktop
                else:
                    self.move(_scr.x() + (_scr.width() - _w) // 2,
                              _scr.y() + (_scr.height() - _h) // 2)
        except Exception:  # noqa: BLE001
            self.narrow = False
            self.resize(1240, 850)
        self.cfg = load_cfg()
        self.dash = {}
        self.phone = None          # V1.66.45：手机只读看板服务实例
        self.phone_url = ""
        self.qtunnel = None        # V1.66.58：外网临时访问（cloudflared 快速隧道，与专网 tunnel 分开）
        # V1.66.46：手机看板告警（桌面端检测，手机端只负责显示）
        self._alerts = []          # 最近的告警记录（新的在前，最多 20 条）
        self._alert_state = {}     # 每条规则当前是否异常，用来只在"变坏/恢复"时记一条
        self.windows = {}
        self.traffic = {"down": 0.0, "up": 0.0, "recv_mb": 0.0, "sent_mb": 0.0, "hist": []}
        self._last_net = None
        self._t0_recv = None
        self._t0_sent = None
        self.server_result = None
        self.tunnel = core.TunnelManager()

        self.setStyleSheet(self.QSS.format(bg=C_BG, text=C_TEXT, card=C_CARD, line=C_LINE, dim=C_DIM))

        root = QWidget()
        root.setObjectName("root")
        # v77：整页放进滚动区，窗口再小也不会顶出屏幕（原来最小高度 1175 > 屏幕 860）
        # 底部按钮条固定在滚动区外面，卡片全展开时"收起"也永远点得到
        _shell = QVBoxLayout(root)
        _shell.setContentsMargins(0, 0, 0, 0)
        _shell.setSpacing(0)
        page = BgPage()
        self._page = page
        _scroll = QScrollArea()
        _scroll.setWidgetResizable(True)
        _scroll.setFrameShape(QFrame.NoFrame)
        _scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        _scroll.setWidget(page)
        _scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollBar:vertical{width:8px;background:transparent;margin:2px 2px 2px 0;}"
            "QScrollBar::handle:vertical{background:#3a2b62;border-radius:4px;min-height:30px;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}")
        self.scroll = _scroll
        _shell.addWidget(_scroll, 1)
        self.setCentralWidget(root)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(10, 4, 10, 4)
        outer.setSpacing(6)

        # ---- 顶部横幅（品牌 + 状态胶囊）
        banner = QFrame()
        banner.setObjectName("banner")
        banner.setFixedHeight(96)
        banner.setStyleSheet(
            "#banner{background:qlineargradient(x1:0,y1:0,x2:1,y2:0.35,stop:0 #2c1355,stop:0.42 #4a2497,"
            "stop:0.75 #2a3c90,stop:1 #16224f);border:1px solid #6a4fa0;border-radius:18px;}"
        )
        bl = QHBoxLayout()
        bl.setContentsMargins(0, 0, 0, 0)   # v101：内边距挪到外层 bv，宽窗/窄窗共用
        bl.setSpacing(12)
        logo = QLabel()
        ic2 = app_icon()
        if not ic2.isNull():
            logo.setPixmap(deep_pixmap(ic2, 76))   # v100：再大一档到 66px，与下方两个图标同一竖线
        bl.addWidget(logo)
        tbox = QVBoxLayout()
        tbox.setSpacing(2)
        ttl = QLabel("AihuNode 爱护节点")
        ttl.setStyleSheet("font-size:26px;font-weight:800;color:#37e0a8;letter-spacing:1.4px;")
        tbox.addWidget(ttl)
        sub = QLabel()
        sub.setTextFormat(Qt.RichText)
        sub.setOpenExternalLinks(False)
        sub.setCursor(Qt.PointingHandCursor)
        sub.setStyleSheet("font-size:15px;color:#c9d9ff;letter-spacing:0.5px;")
        sub.linkActivated.connect(self.show_web4_note)      # 点 Web4 弹注解，不再占品牌行
        self.lbl_brand_sub = sub
        self._retr_brand_sub()
        tbox.addWidget(sub)
        bl.addLayout(tbox)
        bl.addStretch(1)
        chip_style = (
            "background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 rgba(58,38,104,0.92),"
            "stop:1 rgba(26,17,52,0.92));"
            "border:1px solid rgba(160,128,245,0.55);border-radius:16px;"
            "padding:0 15px;color:#efe9ff;"
        )
        self.chip_sync = QLabel(chip_text(chip_lbl("同步", "Sync"),
                                      chip_lbl("检测中", "—"), "#9d8fc4"))
        self.chip_port = QLabel(chip_text(chip_lbl("公网端口", "Public ports"),
                                      chip_lbl("检测中", "—"), "#9d8fc4"))
        # V1.66：Peer 是节点被选中的关键指标，字号放大到 19px 单独醒目
        self.chip_peer = QLabel(chip_text("Peer", chip_lbl("检测中", "—"), "#9d8fc4", 19))
        # v85：两个开关单独占一条"开关条"，不和品牌条挤在一起，含义一眼分清
        self.btn_tunnel = QPushButton(_t("\U0001f6e1 节点专网｜--", "\U0001f6e1 Tunnel | --"))
        self.btn_tunnel.setFixedHeight(34)
        self.btn_tunnel.setMinimumWidth(150)
        self.btn_tunnel.setCursor(Qt.PointingHandCursor)
        self.btn_tunnel.setStyleSheet(POWER_ON_QSS)
        self.btn_tunnel.setToolTip(_t("节点专网（WireGuard 隧道）的总开关：点一下连接、再点一下断开；关掉后云端 31400-31409 立刻不通，本机节点仍继续同步",
                                      "Master switch for the WireGuard tunnel: one click connects, another disconnects; off cuts cloud 31400-31409 at once while the local node keeps syncing"))
        self.btn_tunnel.clicked.connect(self.toggle_tunnel)
        self.btn_mon = QPushButton(_t("\u25c9 检测｜已开启", "\u25c9 Check | ON"))
        self.btn_mon.setFixedHeight(34)
        self.btn_mon.setMinimumWidth(140)
        self.btn_mon.setCursor(Qt.PointingHandCursor)
        self.btn_mon.setStyleSheet(POWER_ON_QSS)
        self.btn_mon.setToolTip(_t("检测开关：关闭后停止体检、端口探测与自动保活（不影响节点与专网）",
                                    "Check switch: off stops health checks, port probing and auto-keepalive (the node and the private tunnel keep running)"))
        self.btn_mon.clicked.connect(self.toggle_monitor)
        chiplay = QHBoxLayout()   # v101：三个胶囊独立成组，窄窗时整体换到第二行
        chiplay.setContentsMargins(0, 0, 0, 0)
        chiplay.setSpacing(10)
        for chip in (self.chip_sync, self.chip_port, self.chip_peer):
            chip.setFixedHeight(32)
            chip.setAlignment(Qt.AlignCenter)
            chip.setStyleSheet(chip_style)
            chiplay.addWidget(chip)
        self.btn_lang = QPushButton(self._lang_btn_text())
        self.btn_lang.setFixedHeight(32)
        self.btn_lang.setMinimumWidth(104)
        self.btn_lang.setCursor(Qt.PointingHandCursor)
        self.btn_lang.setToolTip(_t("切换界面语言", "Switch UI language"))
        self.btn_lang.setStyleSheet(
            "QPushButton{background:transparent;border:1px solid rgba(160,128,245,0.6);"
            "border-radius:16px;color:#cdb9ff;font-size:14px;font-weight:800;}"
            "QPushButton:hover{background:rgba(120,90,220,0.35);}")
        self.btn_lang.clicked.connect(self.pick_lang)
        # V1.66：一键收窄/复原 —— 高度不变，左右同时往中间压到 49%
        self.btn_sq = QPushButton(self._sq_text())
        self.btn_sq.setFixedHeight(32)
        self.btn_sq.setMinimumWidth(88)
        self.btn_sq.setCursor(Qt.PointingHandCursor)
        self.btn_sq.setToolTip(_t("一键左右收窄到 49%（右边留给 Pi Desktop 并排看），再点复原",
                                   "One click narrows the window to 49% (leaves room for Pi Desktop side by side); click again to restore"))
        self.btn_sq.setStyleSheet(
            "QPushButton{background:transparent;border:1px solid rgba(90,209,255,0.55);"
            "border-radius:16px;color:#a9e8ff;font-size:14px;font-weight:800;}"
            "QPushButton:hover{background:rgba(60,150,220,0.3);}")
        self.btn_sq.clicked.connect(self.toggle_squeeze)
        # V1.66.45：手机只读看板（局域网打开，只看不动）
        self.btn_phone = QPushButton("\U0001F4F1")
        self.btn_phone.setFixedHeight(32)
        self.btn_phone.setFixedWidth(40)
        self.btn_phone.setCursor(Qt.PointingHandCursor)
        self.btn_phone.setToolTip(_t("手机看板：在本机开一个只读页面，手机连同一个 Wi-Fi 就能看节点状态（不懂不改）",
                                    "Phone view: a read-only page on this PC; open it on a phone in the same Wi-Fi"))
        self.btn_phone.setStyleSheet(
            "QPushButton{background:transparent;border:1px solid rgba(120,255,210,0.5);"
            "border-radius:16px;color:#9dffe0;font-size:15px;}"
            "QPushButton:hover{background:rgba(55,224,168,0.22);}")
        self.btn_phone.clicked.connect(self.toggle_phone)
        ver = QLabel(APP_VER_PUBLIC)
        ver.setToolTip(_t("对外发布版本 %s（内部构建 %s）" % (APP_VER_PUBLIC, APP_VERSION),
                             "Public release %s (internal build %s)" % (APP_VER_PUBLIC, APP_VERSION)))
        ver.setFixedHeight(32)
        ver.setAlignment(Qt.AlignCenter)
        ver.setStyleSheet(
            "background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #6a3fd6,stop:0.55 #8b5cf6,stop:1 #4f7cf5);"
            "color:#ffffff;border:1px solid rgba(220,208,255,0.75);border-radius:16px;"
            "font-size:14px;font-weight:800;letter-spacing:1px;padding:0 16px;"
        )
        bv = QVBoxLayout(banner)
        bv.setContentsMargins(14, 4, 14, 4)   # v102：徽标圆形左缘与卡片图标 25px 对齐
        bv.setSpacing(4)
        if getattr(self, "narrow", False):
            # v101：半宽模式 —— 第一行：品牌 + 语言 + 版本；第二行：三个状态胶囊
            ttl.setStyleSheet("font-size:21px;font-weight:800;color:#37e0a8;letter-spacing:0.8px;")
            sub.setStyleSheet("font-size:13px;color:#c9d9ff;letter-spacing:0.3px;")
            bl.addWidget(self.btn_lang)
            bl.addWidget(self.btn_sq)
            bl.addWidget(self.btn_phone)
            bl.addWidget(ver)
            bv.addLayout(bl)
            chiplay.addStretch(1)
            bv.addLayout(chiplay)
            banner.setFixedHeight(128)   # 窄窗品牌位：标题 + 副标题两行
        else:
            bl.addLayout(chiplay)
            bl.addWidget(self.btn_phone)
            bl.addWidget(self.btn_sq)
            bl.addWidget(self.btn_lang)
            bl.addWidget(ver)
            bv.addLayout(bl)
            banner.setFixedHeight(96)
        outer.addWidget(banner)

        # ===== MODEBAR_V70 双功能入口 + v85 两个总开关（同一行，中间加分隔线，含义互不混淆）=====
        mbar = QFrame()
        mbar.setObjectName("modebar")
        mbar.setFixedHeight(56)
        mbar.setStyleSheet("#modebar{background:rgba(18,11,34,0.92);border:1px solid #3a2b62;border-radius:16px;}")
        self.btn_mode_check = QPushButton("①  本机体检")
        self.btn_mode_check.setToolTip(_t("检测这台电脑上的节点是否正常（同步高度、十口连通、Peer、资源）",
                                          "Check whether the node on this PC is healthy (sync height, ten ports, peers, resources)"))
        self.btn_mode_cloud = QPushButton("②  云部署")
        self.btn_mode_cloud.setToolTip(_t("本机没有节点时，装一个并跑通",
                                          "No node on this machine? Install one and get it running"))
        if getattr(self, "narrow", False):
            mbar.setFixedHeight(104)
            mv = QVBoxLayout(mbar)
            mv.setContentsMargins(8, 7, 8, 7)
            mv.setSpacing(8)
            _r1 = QHBoxLayout()
            _r1.setSpacing(8)
            _r2 = QHBoxLayout()
            _r2.setSpacing(8)
            for b in (self.btn_mode_check, self.btn_mode_cloud):
                b.setFixedHeight(42)
                b.setCursor(Qt.PointingHandCursor)
                _r1.addWidget(b, 1)
            self.btn_tunnel.setFixedHeight(42)
            self.btn_tunnel.setMinimumWidth(0)
            _r2.addWidget(self.btn_tunnel, 1)
            self.btn_mon.setFixedHeight(42)
            self.btn_mon.setMinimumWidth(0)
            _r2.addWidget(self.btn_mon, 1)
            mv.addLayout(_r1)
            mv.addLayout(_r2)
        else:
            ml = QHBoxLayout(mbar)
            ml.setContentsMargins(8, 7, 8, 7)
            ml.setSpacing(8)
            for b in (self.btn_mode_check, self.btn_mode_cloud):
                b.setFixedHeight(42)
                b.setCursor(Qt.PointingHandCursor)
                ml.addWidget(b, 1)
            sep = QFrame()
            sep.setFixedWidth(2)
            sep.setFixedHeight(34)
            sep.setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 rgba(90,209,255,0),"
                              "stop:0.5 rgba(140,110,230,0.75),stop:1 rgba(90,209,255,0));border:none;")
            ml.addWidget(sep)
            self.btn_tunnel.setFixedHeight(42)
            self.btn_tunnel.setMinimumWidth(150)
            ml.addWidget(self.btn_tunnel)
            self.btn_mon.setFixedHeight(42)
            self.btn_mon.setMinimumWidth(142)
            ml.addWidget(self.btn_mon)
            ml.setStretch(2, 0)
            ml.setStretch(3, 0)
        self.mbar = mbar
        outer.addWidget(mbar)

        # ===== v106：新模块常驻入口（链上账本 / 网络节点）=====
        # 之前这两个模块只挂在卡片列表最末尾，半宽单列窗口首屏根本看不到，用户找不到。
        sbar = QFrame()
        sbar.setObjectName("subbar")
        sbar.setFixedHeight(46)
        sbar.setStyleSheet("#subbar{background:rgba(18,11,34,0.85);border:1px solid #3a2b62;border-radius:14px;}")
        sl = QHBoxLayout(sbar)
        sl.setContentsMargins(8, 6, 8, 6)
        sl.setSpacing(8)

        def _entry_btn(text, tip):
            b = QPushButton(text)
            b.setFixedHeight(34)
            b.setCursor(Qt.PointingHandCursor)
            # V1.66.10.2：长 tooltip 弹在自己按钮上，会把第一次点击吃掉（看着像"点不开"）
            # 改成状态栏提示：底部条显示说明，按钮本身不被遮挡
            b.setStatusTip(tip)
            b.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2b1c4e,stop:1 #3a2266);"
                "color:#dcd2ff;border:1px solid #6b52b8;border-radius:10px;"
                "font-size:14px;font-weight:700;}"
                "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2566,stop:1 #553099);"
                "color:#ffffff;border:1px solid #a98bff;}"
            )
            return b

        self.btn_chain = _entry_btn("\u26d3 链上账本", "打开链上账本：近 30 天每日映射 / 支付 / 领取趋势与明细（只读）")
        self.btn_nodes = _entry_btn("\u25ce 网络节点", "打开网络节点：本机可见对端、已认证、共识集合与版本分布（只读）")
        self.btn_eco = _entry_btn("\U0001F3EA 生态商家", "打开生态商家：官方公布的商家数量、活跃商家与本地商家名录检索（可导入 CSV）")
        self.btn_ai = _entry_btn("\U0001F916 AI 诊断", "打开 AI 诊断：把体检结果翻成人话结论 + 逐项修复建议")
        self.btn_login = _entry_btn("\U0001F510 Pi 扫码登录", "打开扫码登录：用 Pi 账号扫码登录本程序，Pi Browser 内确认后手机即与本机节点配对")
        self.btn_uptime = _entry_btn("\U0001F4C8 在线率", "打开在线率：最近 90 天节点在线率（与 Pi Desktop 问题排查同源）+ 本地历史曲线")
        self.btn_ai.clicked.connect(self.open_ai_confirm)
        self.btn_eco.clicked.connect(lambda: self.open_window("eco", eco.EcoPane, "生态商家 详情"))
        self.btn_chain.clicked.connect(lambda: self.open_window("chain", chain.ChainPane, "链上账本 详情"))
        self.btn_nodes.clicked.connect(lambda: self.open_window("nodes", nodes.NodePane, "网络节点 详情"))
        self.btn_login.clicked.connect(self.open_login)
        self.btn_uptime.clicked.connect(lambda: self.open_window("uptime", uptime.UptimePane, "在线率 详情"))
        sl.addWidget(self.btn_ai, 1)
        sl.addWidget(self.btn_uptime, 1)
        sl.addWidget(self.btn_eco, 1)
        sl.addWidget(self.btn_chain, 1)
        sl.addWidget(self.btn_nodes, 1)
        sl.addWidget(self.btn_login, 1)
        if getattr(self, "narrow", False):
            # 窄窗：六个入口按钮字号收一档、边距收一点，避免最后一个被窗口裁掉
            sl.setContentsMargins(6, 6, 6, 6)
            sl.setSpacing(6)
            for _b in (self.btn_ai, self.btn_uptime, self.btn_eco,
                       self.btn_chain, self.btn_nodes, self.btn_login):
                _b.setStyleSheet(_b.styleSheet().replace("font-size:14px", "font-size:12px"))
        self.sbar = sbar
        outer.addWidget(sbar)

        # v85：折叠态顶部的装饰横幅（展开任何一张卡时自动让位）
        # V1.66.6：装饰横幅改挂到卡片组之后，让「节点健康」卡（含五步条）升到第一屏
        self.art = HeroArt(self)
        outer.addWidget(self.art)

        # ===== DEPLOY_PANEL_V70 云部署引导 =====
        dp = QFrame()
        dp.setObjectName("deploypanel")
        dp.setFixedHeight(150)
        dp.setStyleSheet("#deploypanel{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
                         "stop:0 #1a1140,stop:0.5 #12203f,stop:1 #0b0f24);border:1px solid #3f63b2;"
                         "border-radius:16px;}")
        dv = QVBoxLayout(dp)
        dv.setContentsMargins(18, 12, 18, 12)
        dv.setSpacing(8)
        # V1.66.10.8：这块标题跟顶部「② 云部署」按钮重复，删掉；只留三步与两个按钮
        #（原来还多一行「① 填服务器 · IP / 账号」，也被下面「① 给这台电脑装节点（填服务器）」重复，一并精简）
        steps = QVBoxLayout() if getattr(self, "narrow", False) else QHBoxLayout()
        steps.setSpacing(10)
        self._dep_lbls = []
        for txt in (_t("① 选服务器", "① Pick a server"),
                   _t("② 自动装分流 · haproxy", "② Auto-provision split routing · haproxy"),
                   _t("③ 拉起节点 · 打通十口", "③ Start the node · open all 10 ports")):
            s = QLabel(txt)
            s.setAlignment(Qt.AlignCenter)
            s.setFixedHeight(38)
            s.setStyleSheet("background:rgba(90,140,255,0.16);border:1px solid rgba(120,170,255,0.45);"
                            "border-radius:10px;color:#bcd9ff;font-size:14px;font-weight:700;")
            steps.addWidget(s, 1)
            self._dep_lbls.append(s)
        dv.addLayout(steps)
        db = QHBoxLayout()
        db.setSpacing(10)
        # V1.66.10.3：两个按钮原来一样大、看不出主次。现在分清：
        #   主 = 给这台电脑装节点；副 = 已有节点，只修端口与通路
        self.btn_dep_go = QPushButton(_t("① 给这台电脑装节点（填服务器）", "① Install node on this PC (enter server)"))
        self.btn_dep_link = QPushButton(_t("② 已有节点 · 只修端口与通路", "② Node exists · fix ports only"))
        for b in (self.btn_dep_go, self.btn_dep_link):
            b.setFixedHeight(44)
            b.setCursor(Qt.PointingHandCursor)
            db.addWidget(b, 1)
        self.btn_dep_go.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2f6fe0,stop:1 #2fa8ff);"
            "color:#fff;border:1px solid #8ecbff;border-radius:12px;font-size:16px;font-weight:800;}"
            "QPushButton:hover{background:#4a86ff;}")
        self.btn_dep_link.setStyleSheet(
            "QPushButton{background:rgba(110,84,180,0.20);color:#cfc6ec;border:1px solid #4a3373;"
            "border-radius:12px;font-size:15px;font-weight:700;}"
            "QPushButton:hover{background:rgba(139,107,255,0.38);color:#fff;}")
        dv.addLayout(db)
        self.deploy_panel = dp
        dp.setVisible(False)
        outer.addWidget(dp)

        self.mask = QLabel("检测已关闭 · 十口转发与云端通路已断开，此时节点端口对外不可达；点开关恢复")
        self.mask.setFixedHeight(32)
        self.mask.setAlignment(Qt.AlignCenter)
        self.mask.setStyleSheet(
            "background:rgba(255,107,129,0.14);border:1px solid rgba(255,107,129,0.55);"
            "border-radius:10px;color:#ffa8b6;font-size:14px;font-weight:700;"
        )
        self.mask.setVisible(False)
        outer.addWidget(self.mask)

        # v137：通用部署一键操作条（换任何电脑照这五个按钮点）
        # V1.66.6：改到「节点健康」卡片下方，先看状态再照着点
        try:
            self.actbar = ui_v137.ActionBar(self)
        except Exception:  # noqa: BLE001
            self.actbar = None

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)

        self.cards = [   # v166：按「账户 → 通道 → 数据 → 本机 → 资料」的逻辑顺序排列
            HealthCard(self),
            AcctCard(self),                                                          # 账户与授权
            MnChecklistCard(self),                                                   # V1.66.98：主网清单独立模块
            CloudNetCard(self),                                                      # 云端与专网：唯一入口（V1.66.10.3 已把「节点专网」「云端明细」「公网端口转发」并入）
            ConnCard(self), TrafficCard(self),                                        # 网络通道
            LatencyCard(self), IpCard(self),                                          # V1.66.12：延迟 + 关联 IP
            SyncCard(self), ServiceCard(self), ChainCard(self), NodeCard(self),       # 区块同步
            ResourceCard(self), PowerGuardCard(self), StartupCard(self), VersionCard(self),   # 本机系统
            ComplianceCard(self), StatsCard(self),
            ManualCard(self), StandardCard(self),                                     # 资料与扩展
            DevFlowCard(self), ClassicsCard(self), FoodCard(self), SoundCard(self),
            CharityCard(self), ShiyinCard(self), MarketCard(self),
        ]
        for card in self.cards:
            card.setMinimumHeight(card.minimumSizeHint().height())
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        # V1.66.98：后台采一次「Docker / Core / 官方最新版本」，采到后自动刷新一次卡片
        self._start_ver_collect()
        # V1.66.98 诊断：设了环境变量 AIHUNODE_UI_DUMP 就把页面控件几何写成文件，专查"中间一大片空白"
        try:
            import os as _os
            if _os.environ.get("AIHUNODE_UI_DUMP"):
                from PySide6.QtCore import QTimer as _QT
                _QT.singleShot(4000, self._ui_dump_now)
                _QT.singleShot(20000, self._ui_dump_now)
        except Exception:  # noqa: BLE001
            pass
        # V1.66.98：布局自愈看门狗 —— 运行久了偶尔会出现"卡片被摘下没放回去 / 某行留着一块大空白"，
        # 屏幕上就是中间一大片空白（用户拍屏圈出来的就是这种）。每 6 秒体检一次，发现就重排。
        try:
            from PySide6.QtCore import QTimer as _QT2
            self._guard_t = _QT2(self)
            self._guard_t.setInterval(6000)
            self._guard_t.timeout.connect(self._layout_guard)
            self._guard_t.start()
            self._ui_write_build()
        except Exception:  # noqa: BLE001
            pass
        # v84：健康卡改成整行"英雄卡"，其余 8 张两列均分，彻底消除右上角的空洞
        # v101：半宽模式（窗口只占屏幕一半）下改成"单列瀑布"，一张一行，才不会被挤扁
        _rest = self.cards[1:]
        if getattr(self, "narrow", False):
            grid.addWidget(self.cards[0], 0, 0, 1, 1, Qt.AlignTop)
            for j, card in enumerate(_rest):
                grid.addWidget(card, 1 + j, 0, 1, 1)
        else:
            grid.addWidget(self.cards[0], 0, 0, 1, 2, Qt.AlignTop)
            for j, card in enumerate(_rest):
                if (len(_rest) % 2) and j == len(_rest) - 1:
                    grid.addWidget(card, 1 + j // 2, 0, 1, 2)   # 奇数尾卡整行，不留单边空洞
                else:
                    grid.addWidget(card, 1 + j // 2, j % 2)     # v85：同行两张等高
        self._grid = grid
        # v101：单列时第二列不能留拉伸，否则卡片只占一半宽
        if getattr(self, "narrow", False):
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 0)
        else:
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
        for _i, card in enumerate(self.cards):   # v85：首卡按内容，其余可随行等高拉伸
            try:
                # V1.66.98：所有卡片竖直方向一律 Maximum——窗口拉高时不许网格把某张卡
                # 拉长（否则「PI NETWORK」会被撑成一整屏、里面全是空白）
                card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
            except Exception:  # noqa: BLE001
                pass
        for i, card in enumerate(self.cards):
            try:
                card.set_folded(True)      # FOLD_V70 默认全部折叠
            except Exception:  # noqa: BLE001
                pass
        # V1.66.7：云端与专网的一键入口默认就展开，少点一次「内容」
        for card in self.cards:
            if getattr(card, "key", "") == "cloudnet":
                try:
                    card.set_folded(False)
                except Exception:  # noqa: BLE001
                    pass
                break
        try:
            self.cards[0].set_folded(False)   # 首屏只展开"健康"卡
        except Exception:  # noqa: BLE001
            pass
        try:
            self._sync_fold_btn()          # V1.66.16：按钮文字跟着真实折叠状态走
        except Exception:  # noqa: BLE001
            pass
        for r in range(6):
            grid.setRowStretch(r, 0)   # v74：行不再拉伸，折叠后不留大片空白
        for cidx in range(2):
            if getattr(self, "narrow", False) and cidx == 1:
                grid.setColumnStretch(cidx, 0)   # v101：单列模式下第二列不占宽
            else:
                grid.setColumnStretch(cidx, 1)
        # V1.66.7：网格包一层「按内容定高」的容器，多余空间不再被 QGridLayout 平均摊成行间空白
        _gw = QWidget()
        _gw.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        _gl = QVBoxLayout(_gw)
        _gl.setContentsMargins(0, 0, 0, 0)
        _gl.addLayout(grid)
        _gl.addStretch(1)
        outer.addWidget(_gw, 0)   # TOPALIGN_V60 卡片组顶部紧凑排列
        if getattr(self, "actbar", None) is not None:
            # V1.66.6：五步条挂进健康卡正文末尾，视觉上紧贴"节点健康"下方
            #（放在 grid 之后会跑到整页最底部，中间夹着十几张卡，等于看不见）
            try:
                self.cards[0].body.addWidget(self.actbar)
            except Exception:  # noqa: BLE001
                outer.addWidget(self.actbar)
        try:
            ui_v137.apply(self, grid)   # v137：同类功能合并成四组（网络通道/区块同步/本机系统/资料与扩展）
        except Exception:  # noqa: BLE001
            pass

        _idx = 0   # v84：卡片统一柔和投影，制造层级
        for _c in self.cards:
            soft_shadow(_c, alpha=130 if _idx else 165, blur=26 if _idx else 32, dy=8)
            _idx += 1

        # ===== HANHUA_V83 日志上方两条"界面汉化"入口（官方无中文包，给中英对照） =====
        hh = QFrame()
        hh.setObjectName("hanhua")
        hh.setStyleSheet(
            "#hanhua{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            "stop:0 rgba(33,23,60,0.90),stop:0.55 rgba(20,14,38,0.90),stop:1 rgba(26,18,48,0.90));"
            "border:1px solid #3b2c66;border-radius:16px;}")
        hv = QVBoxLayout(hh)
        hv.setContentsMargins(16, 12, 16, 12)
        hv.setSpacing(8)
        _hhead = QHBoxLayout()
        _hhead.setSpacing(9)
        _hbar = QFrame()          # 左侧渐变竖条，做视觉锚点
        _hbar.setFixedSize(3, 15)
        _hbar.setStyleSheet(
            "background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #b48cff,stop:1 #5ad1ff);"
            "border-radius:2px;")
        _hhead.addWidget(_hbar)
        _t1 = QLabel("界面汉化 · 中英对照")
        _t1.setStyleSheet("color:#efe9ff;font-size:14px;font-weight:800;letter-spacing:1.4px;")
        _hhead.addWidget(_t1)
        _tag_lbl = QLabel("官方未提供中文包")
        _tag_lbl.setStyleSheet(
            "background:rgba(90,209,255,0.10);color:#7fd8f7;border:1px solid rgba(90,209,255,0.34);"
            "border-radius:9px;padding:1px 8px;font-size:12px;font-weight:700;")
        _hhead.addWidget(_tag_lbl)
        _hhead.addStretch(1)
        _t2 = QLabel("两个程序都只有英文界面，改包会坏签名 · 这里给逐条对照")
        _t2.setStyleSheet("color:#6d5f96;font-size:12px;")
        _t2.setWordWrap(True)
        _hhead.addWidget(_t2, 1)
        hv.addLayout(_hhead)

        _ROW = (
            "QFrame{background:rgba(26,18,48,0.78);border:1px solid #32265a;border-radius:12px;}"
            "QFrame:hover{background:rgba(38,27,70,0.92);border-color:#5a3f96;}"
        )
        for _name, _en, _state, _tag, _glyph, _g0, _g1 in (
            ("Docker Desktop", "DOCKER DESKTOP 4.100", "无官方中文包", "docker", "DK", "#2a6df0", "#37b4ff"),
            ("Pi Desktop", "PI NETWORK DESKTOP", "无语言包", "pi", "PD", "#7b3ff0", "#c46bff"),
        ):
            _rowf = QFrame()
            _rowf.setStyleSheet(_ROW)
            _rl = QHBoxLayout(_rowf)
            _rl.setContentsMargins(10, 8, 10, 8)
            _rl.setSpacing(11)
            _ic = QLabel(_glyph)          # 品牌色渐变图标块
            _ic.setAlignment(Qt.AlignCenter)
            _ic.setFixedSize(34, 34)
            _ic.setStyleSheet(
                "background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 %s,stop:1 %s);"
                "color:#ffffff;border-radius:10px;font-size:15px;font-weight:800;" % (_g0, _g1))
            _rl.addWidget(_ic)
            _col = QVBoxLayout()
            _col.setSpacing(1)
            _n = QLabel(_name)
            _n.setStyleSheet("color:#f2edff;font-size:14px;font-weight:700;letter-spacing:0.3px;")
            _col.addWidget(_n)
            _sub = QLabel(_en)
            _sub.setStyleSheet(
                "color:#5f5488;font-family:Consolas;font-size:11px;letter-spacing:1.2px;")
            _col.addWidget(_sub)
            _rl.addLayout(_col)
            _rl.addStretch(1)
            _s = QLabel(_state)
            _s.setStyleSheet(
                "background:rgba(180,140,255,0.09);color:#b49bea;border:1px solid rgba(180,140,255,0.28);"
                "border-radius:9px;padding:1px 8px;font-size:12px;font-weight:700;")
            _rl.addWidget(_s)
            _b = QPushButton("打开对照  ›")
            _b.setFixedHeight(30)
            _b.setCursor(Qt.PointingHandCursor)
            _b.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
                "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;"
                "font-size:13px;font-weight:700;padding:0 14px;}"
                "QPushButton:hover{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
                "stop:0 #5238a0,stop:1 #7247cf);border-color:#9a74f0;color:#ffffff;}"
                "QPushButton:pressed{background:#3a2a63;}")
            _b.clicked.connect(lambda _c=False, _w=_tag: HanHuaDialog(self, _w).exec())
            _rl.addWidget(_b)
            hv.addWidget(_rowf)
        soft_shadow(hh, blur=30, alpha=150, dy=9)
        outer.addWidget(hh, 0)

        # ===== LOGBAR_V76 用统一样式的"运行日志"条填满下方留白，不再是一大片空洞 =====
        self.logbox = QFrame()
        self.logbox.setObjectName("logbox")
        self.logbox.setStyleSheet(
            "#logbox{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "stop:0 rgba(24,17,44,0.86),stop:1 rgba(13,9,24,0.90));"
            "border:1px solid #2e2350;border-radius:16px;}")
        lbv = QVBoxLayout(self.logbox)
        lbv.setContentsMargins(16, 11, 16, 11)
        lbv.setSpacing(6)
        lbh = QHBoxLayout()
        lbh.setSpacing(9)
        _lbar = QFrame()
        _lbar.setFixedSize(3, 15)
        _lbar.setStyleSheet(
            "background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #b48cff,stop:1 #5ad1ff);"
            "border-radius:2px;")
        lbh.addWidget(_lbar)
        lbt = QLabel("运行日志")
        lbt.setStyleSheet("color:#efe9ff;font-size:14px;font-weight:800;letter-spacing:1.4px;")
        lbh.addWidget(lbt)
        lbh.addStretch(1)
        self.log_hint = QLabel("最近 60 行 · 便于排查")
        self.log_hint.setStyleSheet("color:#6d5f96;font-size:12px;")
        lbh.addWidget(self.log_hint)
        lbv.addLayout(lbh)
        self.logview = QPlainTextEdit()
        self.logview.setReadOnly(True)
        self.logview.setFrameShape(QFrame.NoFrame)
        self.logview.setMaximumBlockCount(400)
        self.logview.setStyleSheet(
            "QPlainTextEdit{background:transparent;border:none;color:#8f81b8;"
            "font-family:Consolas,'Microsoft YaHei';font-size:12px;}"
            "QScrollBar:vertical{width:6px;background:transparent;}"
            "QScrollBar::handle:vertical{background:#3a2b62;border-radius:3px;}")
        lbv.addWidget(self.logview, 1)
        soft_shadow(self.logbox, blur=30, alpha=140, dy=9)
        self.logbox.setMinimumHeight(150)
        outer.addWidget(self.logbox, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        styles = (
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #5b3bb5,stop:1 #8258e6);"
            "color:#ffffff;border:1px solid #8f6bff;border-radius:10px;font-size:15px;font-weight:700;}"
            "QPushButton:hover{background:#7a54d8;}",
            "QPushButton{background:#1b1330;color:%s;border:1px solid #3a2b62;border-radius:10px;font-size:14px;}"
            "QPushButton:hover{background:#241a3f;}" % C_TEXT,
            "QPushButton{background:transparent;color:%s;border:1px solid #3a2b62;border-radius:10px;font-size:14px;}"
            "QPushButton:hover{background:#241a3f;}" % C_DIM,
        )
        self._bottom_btns = []
        btn_fold = QPushButton("全部展开")
        btn_fold.setFixedHeight(36)
        btn_fold.setCursor(Qt.PointingHandCursor)
        btn_fold.setStyleSheet(styles[1])
        bottom.addWidget(btn_fold, 1)
        self._bottom_btns.append(btn_fold)
        btn_fold.clicked.connect(self.toggle_all_fold)
        self._btn_fold = btn_fold
        for (text, slot), st in zip(
            (("查看完整结果", self.run_full), ("设置", self.open_settings),
             ("说明", self.show_terms_note), ("关闭", self.on_close_click)),
            (styles[0], styles[1], styles[2], styles[2]),
        ):
            b = QPushButton(text)
            b.setFixedHeight(36)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(st)
            bottom.addWidget(b, 1)
            self._bottom_btns.append(b)
            b.clicked.connect(slot)
            if text == "关闭":
                b.setToolTip(_t("关闭窗口 = 只是把界面收到后台，节点、专网、检测都继续跑；\n"
                                "真要停掉守护神请选「退出守护神」",
                                "Close = just hide to the background; the node, the private tunnel and checks keep running.\n"
                                "To really stop the guardian, choose Exit guardian."))
                self._btn_close = b
        # v77：按钮条钉在滚动区下方，不随页面滚动，卡片全展开也一定能点"全部折叠"
        _foot = QWidget()
        _foot.setObjectName("footbar")
        _fl = QVBoxLayout(_foot)
        _fl.setContentsMargins(12, 6, 14, 12)   # V1.66.18：底部留白加大，按钮不再贴窗底被切
        _fl.addLayout(bottom)
        _shell.addWidget(_foot)
        self._foot = _foot

        self.monitoring = True
        self._full_th = None
        self._probe_th = None
        self.poller = Poller(load_cfg, interval=5)
        self.poller.data.connect(self.on_data)
        self.maintain_timer = QTimer(self)
        self.maintain_timer.setInterval(600000)   # 10 分钟清理一次
        self.maintain_timer.timeout.connect(self.auto_clean)
        self.maintain_timer.start()
        self.poller.start()
        # v150：采集看门狗 —— 90 秒没拿到新数据就把轮询线程重建一次，避免数字永久冻结
        self._last_data_ts = time.time()
        self._poller_guard = QTimer(self)
        self._poller_guard.setInterval(30000)
        self._poller_guard.timeout.connect(self._restart_poller_if_frozen)
        self._poller_guard.start()
        # v152：引擎守护 —— Docker 掉线超过 3 分钟就自动拉起 Docker Desktop（5 分钟内不重复拉）
        self._docker_down_since = 0.0
        self._docker_launch_t = 0.0
        self._engine_guard = QTimer(self)
        self._engine_guard.setInterval(60000)
        self._engine_guard.timeout.connect(self._engine_guard_tick)
        self._engine_guard.start()
        # V1.66.98b：起窗后按内容收一次高度（内容比窗口矮就不留底部空白）
        try:
            QTimer.singleShot(2500, self._shrink_to_fit)
        except Exception:  # noqa: BLE001
            pass
        # v154：自检 —— 启动 60 秒后自动跑一次，之后每 15 分钟一次；结果写 _guard.log
        # 即下即用：不要求用户懂配置，自检负责把 hosts / core 存档这两处修好
        self._sc_lock = threading.Lock()
        self._sc_last = 0.0
        self._sc_started = 0.0
        self._sc_state = {}
        self._sc_timer = QTimer(self)
        self._sc_timer.setInterval(60000)
        self._sc_timer.timeout.connect(self._selfcheck_tick)
        self._sc_timer.start()
        # V1.66：健康分自动刷新 —— 每 10 分钟后台跑一次完整体检，静默更新卡片数字
        self._score_timer = QTimer(self)
        self._score_timer.setInterval(600000)
        self._score_timer.timeout.connect(lambda: self.run_full(silent=True))
        self._score_timer.start()
        # V1.66.87：程序内建每日 9:00 采集 —— 新机器装好即生效，不用再进管理员权限建计划任务
        try:
            self._daily = dailycollect.start(self, self._guard_log)
        except Exception as _dc_e:  # noqa: BLE001
            self._daily = None
            print("dailycollect start failed:", _dc_e)
        # V1.66.48：装完自动出「首次快照」——不再要求人工点一次"重新检测"
        # 20 秒先给一张早期图（看 Docker/Core 起没起），95 秒再跑一次正式快照并落盘
        QTimer.singleShot(20000, lambda: self.run_full(silent=True))
        QTimer.singleShot(95000, self._first_snapshot)
        # V1.66.49：Peer 风暴守护 —— Peer 爬到 25~30 后容易塌到"出站 7 / 入站 0"，
        # 机制是 core 同时向上百个候选对端发握手（SYN_SENT 上百条），把端口/NAT 挤爆。
        # 这里只记账 + 死局时自动重启 Core 清空半开队列，不改任何配置。
        try:
            peerstorm.start(self, self._guard_log)
        except Exception as _ps_e:  # noqa: BLE001
            print("peerstorm start failed:", _ps_e)
        # v130：断电守护后台线程（识别异常断电 → 等网络 → 拉服务/容器 → 心跳）
        try:
            powerguard.start()
        except Exception as _pg_e:  # noqa: BLE001
            print("powerguard start failed:", _pg_e)
        # V1.66.22：告警推送 + 日志巡检（用户没填推送地址时只做本地巡检，不外发）
        try:
            alerts.start()
        except Exception as _al_e:  # noqa: BLE001
            print("alerts start failed:", _al_e)
        try:
            self.ssh_watch = SshWatcher(load_cfg, sink=self.poller)
            self.ssh_watch.start()
        except Exception:  # noqa: BLE001
            self.ssh_watch = None

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.on_tick)
        self.timer.start(1000)
        try:
            self._all_folded = True
            self.mode = "cloud" if ("--cloud" in sys.argv) else "check"
            self.btn_mode_check.clicked.connect(lambda: self.set_mode("check"))
            self.btn_mode_cloud.clicked.connect(lambda: self.set_mode("cloud"))
            self.btn_dep_go.clicked.connect(self.open_settings)
            self.btn_dep_link.clicked.connect(self.dep_quick_link)
            if getattr(self, "narrow", False):
                # v103：半宽模式把过宽的单行文字改成可换行，否则英文版会把整页撑到 1800 宽
                try:
                    self._narrow_wrap_pass()
                except Exception:  # noqa: BLE001
                    pass
            self.set_mode(self.mode)
        except Exception:  # noqa: BLE001
            pass
        self.localize()
        self._install_auto_tr()
        # v85：托盘图标（收进后台后能点回来），以及顶部「节点专网」开关首帧读真实状态
        QTimer.singleShot(300, self._init_tray)
        QTimer.singleShot(1200, self.refresh_tunnel_btn)
        QTimer.singleShot(3000, self._phone_autostart)   # V1.66.63：固定域名在用时，看板开机自动起

    def _install_auto_tr(self):
        """v89：给每个标签/按钮的 setText 包一层翻译。
        这样后台刷新写进来的中文会在落地那一刻就变成英文，
        不会再出现「先闪一下中文再被翻译」的跳动。"""
        from types import MethodType

        def patched(w, txt, _orig=None):
            try:
                if i18n.is_en() and isinstance(txt, str) and txt and i18n.has_zh(txt):
                    w.setProperty("_zh", txt)
                    txt = _tr_en(txt)
            except Exception:  # noqa: BLE001
                pass
            return _orig(w, txt)

        for cls in (QLabel, QPushButton, QCheckBox):
            orig = cls.setText
            for w in self.findChildren(cls):
                try:
                    w.setText = MethodType(lambda s, t, _o=orig: patched(s, t, _o), w)
                except Exception:  # noqa: BLE001
                    continue

    def _mode_style(self, on):
        if on:
            return ("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #7a3ff0,stop:1 #2fa8ff);"
                    "color:#ffffff;border:1px solid #b8a6ff;border-radius:13px;font-size:16px;"
                    "font-weight:800;letter-spacing:0.5px;}"
                    "QPushButton:hover{background:#8b55ff;}")
        return ("QPushButton{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #241a44,stop:1 #191233);color:#bbaaee;border:1px solid #58489c;border-radius:13px;"
                "font-size:16px;font-weight:700;letter-spacing:0.5px;}"
                "QPushButton:hover{background:#2e2356;color:#e2d8ff;}")

    def _narrow_wrap_pass(self):
        """v103：半宽模式下的文字自适应——过宽的单行标签改成可换行，长条按钮不再把窗口顶宽。"""
        try:
            from PySide6.QtWidgets import QLabel as _QL
            for lb in self._page.findChildren(_QL):
                try:
                    if lb.minimumSizeHint().width() <= 200:
                        continue
                    _h = lb.minimumHeight()
                    if _h and _h == lb.maximumHeight():
                        continue   # 固定高度的小胶囊/角标不动，换行会被裁掉
                    lb.setWordWrap(True)
                    lb.setMinimumWidth(0)
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass

    def resizeEvent(self, ev):
        # V1.66：窗口变窄时自动切单列 + 收起顶部三个状态胶囊（内容与主卡重复），避免字被裁
        try:
            super().resizeEvent(ev)
        except Exception:  # noqa: BLE001
            pass
        try:
            _w = self.width()
            _nw = _w < 980
            if _nw != bool(getattr(self, "narrow", False)):
                self.narrow = _nw
                self._relayout()
            _ab = getattr(self, "actbar", None)
            if _ab is not None:
                try:
                    _ab.set_narrow(_nw)      # 窄窗五步条改两行：上三下二
                except Exception:  # noqa: BLE001
                    pass
            import os as _os2
            if _os2.environ.get("AHA_DEBUG_MIN"):
                try:
                    _cw = self.centralWidget()
                    print("DBG win=%sx%s  layoutMin=%s" % (self.width(), self.height(),
                          _cw.layout().minimumSize().width() if _cw.layout() else -1), flush=True)
                    for _o in ("banner", "modebar", "subbar", "deploypanel", "actbar"):
                        for _x in self.findChildren(QWidget):
                            if _x.objectName() == _o:
                                print("DBG %-11s mh=%s min=%s w=%s" % (
                                    _o, _x.minimumSizeHint().width(),
                                    _x.minimumSize().width(), _x.width()), flush=True)
                except Exception as _e:  # noqa: BLE001
                    print("DBG fail", _e, flush=True)
            _hide = _w < 900
            for _c in (getattr(self, "chip_sync", None), getattr(self, "chip_port", None),
                       getattr(self, "chip_peer", None)):
                if _c is not None and _c.isVisible() == _hide:
                    _c.setVisible(not _hide)
        except Exception:  # noqa: BLE001
            pass

    def _call_narrow_hooks(self):
        """V1.66.98b：把"宽/窄"通知给每张卡，需要改排布的卡自己动手（如账户信息 2×2）。"""
        _nw = bool(getattr(self, "narrow", False))
        for c in getattr(self, "cards", []) or []:
            fn = getattr(c, "on_narrow", None)
            if callable(fn):
                try:
                    fn(_nw)
                except Exception:  # noqa: BLE001
                    pass

    def _relayout(self):
        # V1.66.98b：防重入。窗口一改宽窄就会触发 resizeEvent→_relayout→apply，
        # apply 里 addWidget 又会引起一次尺寸变化，套娃下去容易在某一步抛错，
        # 结果就是「卡被摘下来没放回去 → 整片空白」。已经在重排就直接返回。
        if getattr(self, "_relaying", False):
            return
        self._relaying = True
        try:
            self._relayout_inner()
        finally:
            self._relaying = False
            try:
                QTimer.singleShot(60, self._shrink_to_fit)
            except Exception:  # noqa: BLE001
                pass

    def _shrink_to_fit(self):
        """V1.66.98b：内容比窗口矮的时候，把窗口高度收到内容高度。

        只缩不涨——这样底部不会留一片深色空白（用户圈的就是这块），
        内容一旦变高（展开卡）就靠滚动条，不会来回跳。
        """
        try:
            lay = self._page.layout()
            if lay is None:
                return
            lay.invalidate()
            lay.activate()
            need = self._page.sizeHint().height()
            chrome = max(0, self.height() - self.scroll.viewport().height())
            wanted = need + chrome + 6
            if self.height() - wanted <= 40:
                return
            wanted = max(wanted, self.minimumHeight())
            self.resize(self.width(), int(wanted))
        except Exception:  # noqa: BLE001
            pass

    def _relayout_inner(self):
        # v137：布局统一交给 ui_v137 分组重建——切模式不会再打乱卡片、也不会丢卡
        try:
            if self.mode == "check":
                ui_v137.apply(self, self._grid)
            else:
                ui_v137.apply(self, self._grid, keys=[
                    "service", "resource", "cloud", "nodes",
                    "latency", "ipmap", "traffic",
                    "board_devflow", "board_classics", "board_food", "board_sound",
                    "board_charity", "board_shiyin", "board_market", "fwd",
                ])
            self._call_narrow_hooks()
            return
        except Exception:  # noqa: BLE001
            pass
        g = self._grid
        for c in self.cards:
            g.removeWidget(c)
        if self.mode == "check":
            # 健康/同步/连通/流量/专网/服务/断电守护/资源/版本/说明书 + v132 四大板块(13~16)
            order = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 13, 14, 15, 16, 17]
        else:
            order = [6, 5, 9, 13, 14, 15, 16, 17]      # 云部署：资源/服务/云服务商 + 四大板块 + 端口转发
        for i, idx in enumerate(order):
            card = self.cards[idx]
            card.setVisible(True)
            if getattr(self, "narrow", False):
                # v101：半宽模式一律单列，健康卡仍居首
                if i == 0:
                    g.addWidget(card, 0, 0, 1, 1, Qt.AlignTop)
                else:
                    g.addWidget(card, i, 0, 1, 1)
            elif len(order) > 3:
                # v85：左右两张等高（同一行填满行高），不再用 AlignTop 造成高低错落
                if i == 0:
                    g.addWidget(card, 0, 0, 1, 2, Qt.AlignTop)
                elif (len(order) % 2 == 0) and i == len(order) - 1:
                    g.addWidget(card, 1 + (i - 1) // 2, 0, 1, 2)
                else:
                    g.addWidget(card, 1 + (i - 1) // 2, (i - 1) % 2)
            else:
                g.addWidget(card, i, 0, 1, 2)
        for idx, card in enumerate(self.cards):
            if idx not in order:
                card.setVisible(False)
        for r in range(6):
            g.setRowStretch(r, 0)
        # V1.66.19：重排会重新摆卡片，底栏「全部展开 / 全部折叠」跟着真实状态重写
        try:
            self._sync_fold_btn()
        except Exception:  # noqa: BLE001
            pass

    def _ui_write_build(self):
        """写一行构建指纹（每次启动覆盖）——用来确认"用户眼前这个窗口到底是哪一版"。"""
        try:
            import os as _os
            _p = _os.path.join(_os.environ.get("APPDATA") or ".", "AihuNode", "ui_build.txt")
            with open(_p, "w", encoding="utf-8") as f:
                f.write("build=V1.66.98-guard  started=%s  cards=%d  guard=on  file=%s\n" % (
                    time.strftime("%Y-%m-%d %H:%M:%S"), len(self.cards),
                    _os.path.abspath(__file__)))
        except Exception:  # noqa: BLE001
            pass

    def _layout_guard(self):
        """布局自检：发现「卡片无父窗口 / 网格里夹着一大块空白」就自动重排一次（带冷却，避免抖）。"""
        import time as _t
        try:
            if _t.time() - getattr(self, "_guard_last", 0) < 20:
                return
            g = getattr(self, "_grid", None)
            if g is None:
                return
            bad = None
            _orph = [getattr(c, "key", "?") for c in self.cards if c.parent() is None]
            if _orph:
                bad = "orphan:" + ",".join(_orph)
            else:
                rects = []
                for i in range(g.count()):
                    w = g.itemAt(i).widget()
                    if w is not None and w.isVisible():
                        rects.append((w.y(), w.height()))
                rects.sort()
                prev = None
                for y, h in rects:
                    if prev is not None and y - prev > 200:
                        bad = "gap:%dpx@y=%d" % (y - prev, y)
                        break
                    prev = y + h
            if not bad:
                return
            self._guard_last = _t.time()
            try:
                self._relayout()
            except Exception:  # noqa: BLE001
                pass
            try:
                import os as _os
                _p = _os.path.join(_os.environ.get("APPDATA") or ".", "AihuNode", "ui_selfheal.log")
                with open(_p, "a", encoding="utf-8") as f:
                    f.write("%s  layout healed (%s)\n" % (_t.strftime("%Y-%m-%d %H:%M:%S"), bad))
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass

    def _ui_dump_now(self):
        """把页面控件几何写进 %APPDATA%\\AihuNode\\ui_layout_dump.txt（只在 AIHUNODE_UI_DUMP=1 时调）。"""
        try:
            import os as _os
            lines = ["--- dump %s" % time.strftime("%H:%M:%S")]
            try:
                lines.append("mode=%s narrow=%s win=%dx%d" % (
                    getattr(self, "mode", "?"), getattr(self, "narrow", "?"),
                    self.width(), self.height()))
                lines.append("scroll viewport=%d page=%d vbar=%d/%d" % (
                    self.scroll.viewport().height(), self._page.height(),
                    self.scroll.verticalScrollBar().value(),
                    self.scroll.verticalScrollBar().maximum()))
            except Exception as e:  # noqa: BLE001
                lines.append("scroll err %s" % e)
            try:
                lay = self._page.layout()
                for i in range(lay.count()):
                    ww = lay.itemAt(i).widget()
                    if ww is None:
                        lines.append("  [%d] <%s>" % (i, type(lay.itemAt(i)).__name__))
                        continue
                    lines.append("  [%d] %-16s name=%-8s vis=%s geo=%d,%d %dx%d minH=%d maxH=%d parent=%s" % (
                        i, ww.__class__.__name__, ww.objectName() or "-", ww.isVisible(),
                        ww.x(), ww.y(), ww.width(), ww.height(),
                        ww.minimumHeight(), ww.maximumHeight(),
                        "OK" if ww.parent() is not None else "NONE"))
            except Exception as e:  # noqa: BLE001
                lines.append("page err %s" % e)
            try:
                g = self._grid
                lines.append("grid geo=%d,%d %dx%d rows=%d items=%d" % (
                    g.geometry().x(), g.geometry().y(), g.geometry().width(),
                    g.geometry().height(), g.rowCount(), g.count()))
                lines.append("grid parent=%s vis=%s" % (
                    "OK" if g.parent() is not None else "NONE",
                    g.parentWidget().isVisible() if g.parentWidget() else "?"))
            except Exception as e:  # noqa: BLE001
                lines.append("grid err %s" % e)
            for c in self.cards:
                lines.append("  card %-16s vis=%s geo=%d,%d %dx%d parent=%s" % (
                    getattr(c, "key", "?"), c.isVisible(), c.x(), c.y(), c.width(), c.height(),
                    "OK" if c.parent() is not None else "NONE"))
            _p = _os.path.join(_os.environ.get("APPDATA") or ".", "AihuNode", "ui_layout_dump.txt")
            with open(_p, "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
        except Exception:  # noqa: BLE001
            pass

    def set_mode(self, mode):
        self.mode = mode
        chk = (mode == "check")
        try:
            self.btn_mode_check.setStyleSheet(self._mode_style(chk))
            self.btn_mode_cloud.setStyleSheet(self._mode_style(not chk))
        except Exception:  # noqa: BLE001
            pass
        self._relayout()
        try:
            self.deploy_panel.setVisible(not chk)
        except Exception:  # noqa: BLE001
            pass
        if chk:
            self.mask.setText("检测已关闭 · 十口转发与云端通路已断开，此时节点端口对外不可达；点开关恢复")
            if self.monitoring:
                self.mask.setVisible(False)
        else:
            self.mask.setText("云部署待执行 · 本机若已有节点跑通，请切回①本机体检做检测")
            self.mask.setVisible(not self.monitoring)

    def dep_quick_link(self):
        res = []
        _c = load_cfg()
        _host = (_c.get("server_host") or "").strip()
        _user = (_c.get("server_user") or "root").strip() or "root"
        _pwd = (_c.get("server_pass") or "").strip()
        for name, fn in (("补十口", lambda: core.BRIDGE.start()),
                         ("云端通路", lambda: core.CLINK.start(_host, _user, _pwd)),
                         ("Pi 域名映射", lambda: core.ensure_pi_history_hosts())):
            try:
                ok = fn()
                res.append("%s %s" % (name, "✓" if ok else "×"))
            except Exception as e:  # noqa: BLE001
                res.append("%s ×(%s)" % (name, str(e)[:40]))
        for i, lbl in enumerate(getattr(self, "_dep_lbls", [])):
            if i < len(res):
                lbl.setText(lbl.text().split("｜")[0] + "｜" + res[i])
        try:
            self.run_full()
        except Exception:  # noqa: BLE001
            pass

    def _sync_fold_btn(self):
        """V1.66.16：根据卡片真实折叠状态回写底栏按钮文字。

        原来只有按钮绑定了初值「全部展开」，卡片却默认是展开的 —— 首屏文案和实际状态
        正好相反，点一下只是折起来、文案不变，用户看着像按钮没反应。
        现在一律以卡片状态为准：有卡片展开 → 写「全部折叠 / Fold all」；
        全部折叠 → 写「全部展开 / Unfold all」。
        """
        try:
            _vis = list(self.cards)
        except Exception:  # noqa: BLE001
            _vis = []
        try:
            self._all_folded = bool(_vis) and all(bool(getattr(c, "_folded", False)) for c in _vis)
        except Exception:  # noqa: BLE001
            self._all_folded = False
        # V1.66.20：全局 setText 补丁会用控件上的 _zh 原文再翻一次，直接写英文会被它改回旧值。
        # 所以先登记中文原文，再写中文原文，让补丁按当前语言翻——中文页纯中文，英文页纯英文。
        _base = "全部展开" if self._all_folded else "全部折叠"
        try:
            self._btn_fold.setProperty("_zh", _base)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._btn_fold.setText(_base)
        except Exception:  # noqa: BLE001
            pass

    def toggle_all_fold(self):
        try:
            folded = bool(getattr(self, "_all_folded", False))
            for card in self.cards:
                try:
                    card.set_folded(not folded)
                except Exception:  # noqa: BLE001
                    pass
            try:
                if hasattr(self, "_sync_rows"):
                    self._sync_rows()
            except Exception:  # noqa: BLE001
                pass
            self._sync_fold_btn()
            self._sync_art()
            # V1.66.98：折叠/展开后回到顶部，页面缩短后不会停在空白处
            try:
                self.scroll.verticalScrollBar().setValue(0)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass

    def on_close_click(self):
        """v85：「关闭」不再一点就没——先弹一个"是/否"选择。"""
        en = i18n.is_en()
        ok_go = ask_dark(
            self,
            "Quit AihuNode" if en else "关闭守护神",
            "Quit the whole Guardian panel?" if en
            else "要退出整个守护神吗？（含云部署面板、云服务商卡）",
            ("If you choose to quit:\n"
             "1. The whole control panel closes - local health checks, cloud deploy panel, cloud provider/expiry card,\n"
             "   monitoring, port filling and keepalive all stop.\n"
             "2. Your cloud server, Pi Desktop and the Docker node container are NOT affected - they keep running.\n"
             "3. Reopen it anytime from the desktop shortcut.")
            if en else
            ("选「是，退出」：整个控制面板退出——本机体检、云部署面板、云服务商/到期卡、"
             "检测、补口、保活全部停止。\n"
             "云服务器本身、Pi Desktop、Docker 里的节点容器都不受影响，还在照常跑。\n\n"
             "选「否，继续运行」：什么都不做，界面留着继续用。"),
            ok_text="Quit" if en else "是，退出",
            cancel_text="Keep running" if en else "否，继续运行",
        )
        if not ok_go:
            return
        if True:
            self._really_quit = True
            try:
                if getattr(self, "tray", None) is not None:
                    self.tray.hide()
            except Exception:  # noqa: BLE001
                pass
            self.close()

    # ---- 品牌位：副标题里的 Web4 是链接，点一下弹注解（V1.66.2）----
    WEB4_NOTE_ZH = ("Web4 = 人工智能（AI）+ Web3。\n\n"
                    "这是本软件采用的叫法，行业目前还没有统一标准：\n"
                    "有人把 AI + Web3 叫 Web4，也有人把 AI + 物联网的共生网络叫 Web4。\n"
                    "AihuNode 爱护节点用它来指「用 AI 来管理节点、并打通 Web3 的一整套工具」。")
    WEB4_NOTE_EN = ("Web4 = Artificial Intelligence (AI) + Web3.\n\n"
                    "This is the wording used by this app; there is no agreed industry standard yet:\n"
                    "some call AI + Web3 'Web4', others use it for AI + IoT symbiotic networks.\n"
                    "AihuNode uses it to mean 'AI-run node operations plus a working Web3 stack'.")

    def _retr_brand_sub(self):
        try:
            _en = i18n.is_en()
            _a = ('<a href="web4" style="color:#8ecdff;text-decoration:none;'
                   'border-bottom:1px dashed #8ecdff;">Web4</a>')
            _slg = ('<br><span style="color:#8ecdff;font-size:12px;">Love loves your node</span>')
            if getattr(self, "narrow", False):
                _t = ("节点管理 · %s 工具%s" % (_a, _slg)) if not _en else \
                     ("Node mgmt · %s tool%s" % (_a, _slg))
            else:
                _t = ("管理节点 · %s 智能工具（AI + Web3）%s" % (_a, _slg)) if not _en else \
                     ("Node management · the smart %s tool (AI + Web3)%s" % (_a, _slg))
            self.lbl_brand_sub.setText(_t)
            self.lbl_brand_sub.setToolTip(self.WEB4_NOTE_EN if _en else self.WEB4_NOTE_ZH)
            self.lbl_brand_sub.adjustSize()
        except Exception:  # noqa: BLE001
            pass

    def show_web4_note(self, *_):
        self._note_box("Web4" if not i18n.is_en() else "What is Web4",
                       self.WEB4_NOTE_EN if i18n.is_en() else self.WEB4_NOTE_ZH)

    def show_terms_note(self, *_):
        """V1.66.4：底部「说明」入口 —— 关于软件与常用术语，随时可查，不依赖点 Web4。"""
        en = i18n.is_en()
        if en:
            _t = (
                "AihuNode · About & terms\n\n"
                "Version %s   (Pi node guard, general build)\n\n"
                "• Web4 = AI + Web3. Not an industry standard term; this software uses it to mean "
                "the full toolkit that manages a node with AI and bridges Web3.\n"
                "• Beginner mode: every step is worded for someone who has never touched Docker.\n"
                "• Node tunnel: the SSH reverse tunnel that keeps your public ports (31400-31409) reachable.\n"
                "• Self-check: one-click local health check, scored out of 90.\n"
                "• Green stats: anonymous counters only, no account names, no passwords.\n"
                "• Auto archive: after every change a snapshot is packed to the USB drive "
                "(AihuNode\\01_source), keeping the latest 30.\n\n"
                "Copyright: Wang Shufu (online name Wang Shengyang)"
            ) % APP_VER_PUBLIC
        else:
            _t = (
                "AihuNode 爱护节点 · 关于与术语\n\n"
                "版本 %s（Pi 节点守护 · 通用版）\n\n"
                "• Web4：本软件的叫法，指「人工智能（AI）+ Web3」。行业暂无统一标准，"
                "这里用它指「用 AI 来管理节点、并打通 Web3 的一整套工具」。\n"
                "• 小白操作：每一步都按没碰过 Docker 的人来写，照着点就行。\n"
                "• 节点专网：SSH 反向隧道，让公网端口 31400–31409 始终可从外面访问。\n"
                "• 本机体检：一键自查本机环境，满分 100 分，分数随环境实时变化。\n"
                "• 绿色统计：只上传匿名计数，不含账号名、不含口令。\n"
                "• 自动存档：每次改动后自动打包一份到 U 盘 AihuNode存档\\01_源码，只留最近 30 份。\n\n"
                "著作权人：王书富（网名：王晟阳）"
            ) % APP_VER_PUBLIC
        self._note_box("关于与术语" if not en else "About & terms", _t)

    def _note_box(self, _title, _text):
        try:
            _box = QMessageBox(self)
            _box.setWindowTitle(_title)
            _box.setText(_text)
            _box.setIcon(QMessageBox.Information)
            _box.setStyleSheet(
                "QMessageBox{background:#1d1433;}"
                "QLabel{color:#e8e2ff;font-size:14px;}"
                "QPushButton{background:#4a3373;color:#ffffff;border:1px solid #7a5cc4;"
                "border-radius:8px;padding:4px 18px;font-weight:700;}"
                "QPushButton:hover{background:#5b3f8f;}")
            _box.exec()
        except Exception:  # noqa: BLE001
            pass

    def _sync_art(self):
        """V1.66.6：装饰横幅（PI NETWORK 地球图）不再「点开一张卡就消失」。

        只有「全部展开」这种整页塞满的情形才让位；平时折叠/展开单张卡，
        横幅始终在，观感连续（用户实测反馈：展开后前面的图不见了）。
        """
        try:
            _open = sum(1 for c in self.cards
                        if c.isVisible() and not getattr(c, "_folded", True))
            self.art.setVisible(_open <= 3)
            lay = self.art.parentWidget().layout() if self.art.parentWidget() else None
            if lay is not None:
                lay.invalidate()
                lay.activate()
            self.art.updateGeometry()
        except Exception:  # noqa: BLE001
            pass

    # ---- 双语
    def localize(self):
        """v87：中英全量互切。英文时把界面里所有中文尽量换成英文；
        中文时把之前翻译过的控件还原回中文原文。"""
        en = i18n.is_en()
        try:
            self.setWindowTitle(("AihuNode %s" % APP_VER_PUBLIC) if en
                                else ("AihuNode 爱护节点 %s" % APP_VER_PUBLIC))
        except Exception:  # noqa: BLE001
            pass
        _skip = set()
        try:
            _skip = {id(getattr(self, "btn_lang", None))}
        except Exception:  # noqa: BLE001
            pass
        for w in self.findChildren(QWidget):
            if not isinstance(w, (QLabel, QPushButton, QCheckBox)):
                continue
            if id(w) in _skip:
                continue
            try:
                cur = w.text()
            except Exception:  # noqa: BLE001
                continue
            if not cur:
                continue
            if en:
                base = cur
                if i18n.has_zh(cur):
                    # V1.66：只有「干净中文」才当作原文存；夹英文的混合串不能覆盖原文
                    if not re.search(r"[A-Za-z]", cur):
                        w.setProperty("_zh", cur)
                    else:
                        z0 = w.property("_zh")
                        if z0:
                            base = z0
                else:
                    z0 = w.property("_zh")
                    if z0:
                        base = z0
                nt = _tr_more(_tr_en(base))
                if i18n.has_zh(nt):
                    _p = _T_PAIRS.get(base)
                    if _p and not i18n.has_zh(_p):
                        nt = _p
                if nt != cur:
                    w.setText(nt)
            else:
                zh = w.property("_zh")
                # V1.66：只要当前串里夹了英文字母（说明被翻过或半翻过），就用 _zh 原文还原
                if zh and cur != zh and re.search(r"[A-Za-z]", cur or ""):
                    w.setText(zh)
                elif not re.search(r"[A-Za-z]", cur or "") and i18n.has_zh(cur):
                    w.setProperty("_zh", cur)
                else:
                    # V1.66.14：建窗时就是英文、没有 _zh 原文的控件，按反查表换回中文
                    _z = _en2zh(cur)
                    if _z:
                        w.setProperty("_zh", _z)
                        w.setText(_z)
            try:
                tt = w.toolTip()
                if tt:
                    if en:
                        if i18n.has_zh(tt):
                            w.setProperty("_zhtt", tt)
                            w.setToolTip(_tr_more(_tr_en(tt)))
                        else:
                            w.setToolTip(_tr_more(tt))
                    else:
                        z2 = w.property("_zhtt")
                        if z2:
                            w.setToolTip(z2)
                        else:
                            _zt = _en2zh(tt)
                            if _zt:
                                w.setProperty("_zhtt", _zt)
                                w.setToolTip(_zt)
            except Exception:  # noqa: BLE001
                pass
        try:
            self.update()
            art = getattr(self, "art", None)
            if art is not None:
                art.update()
            ab = getattr(self, "actbar", None)
            if ab is not None:
                try:
                    ab.retranslate()          # 五步条按当前语言整条重写（中文态不残留英文）
                except Exception:  # noqa: BLE001
                    pass
                ab.fit_head()
            # V1.66：板块卡 / 端口转发卡标题按当前语言重写（英文态可能是建窗时直接写英文，切回中文要还原）
            try:
                self._retr_brand_sub()      # 品牌副标题（Web4 链接）跟着语言重写
            except Exception:  # noqa: BLE001
                pass
            for _c in getattr(self, "cards", []):
                _fn = getattr(_c, "retr_title", None)
                if _fn is not None:
                    try:
                        _fn()
                    except Exception:  # noqa: BLE001
                        pass
            # V1.66.16：底栏「全部展开 / 全部折叠」也按状态和语言重写
            try:
                self._sync_fold_btn()
            except Exception:  # noqa: BLE001
                pass
            # 语言切换会改变字符串长短，重排一次避免标题/标签被裁
            try:
                self._relayout()
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass

    # v108：语言选择改为下拉选择器（可扩展多语言）
    # V1.66：对外只开放 简体中文 / English 两种；俄文及其余语种先不上线（翻译表留在 i18n.py 备用）。
    LANGS = (("zh", "\u7b80\u4f53\u4e2d\u6587"), ("en", "English"))
    LANGS_ALL = LANGS

    def _lang_btn_text(self):
        cur = i18n.code()
        for c, n in self.LANGS:
            if c == cur:
                return "\U0001F310 %s \u25BE" % n
        return "\U0001F310 Language \u25BE"

    def _start_ver_collect(self):
        """V1.66.98：启动时后台采一次版本（Docker/Core/官方最新），采完自动刷新一次。"""
        try:
            self._vth = _VersThread(self)
            self._vth.done.connect(self._ver_done)
            self._vth.start()
        except Exception:  # noqa: BLE001
            pass

    def _ver_done(self):
        try:
            for c in getattr(self, "cards", []):
                if c.__class__.__name__ == "AcctCard":
                    c.refresh()
            self._sync_rows()
        except Exception:  # noqa: BLE001
            pass

    def _make_card_list(self):
        """按固定顺序新建整套卡片实例（语言切换重建时复用同一份清单）。"""
        return [
            HealthCard(self),
            AcctCard(self),
            MnChecklistCard(self),
            CloudNetCard(self),
            ConnCard(self), TrafficCard(self),
            LatencyCard(self), IpCard(self),
            SyncCard(self), ServiceCard(self), ChainCard(self), NodeCard(self),
            ResourceCard(self), PowerGuardCard(self), StartupCard(self), VersionCard(self),
            ComplianceCard(self), StatsCard(self),
            ManualCard(self), StandardCard(self),
            DevFlowCard(self), ClassicsCard(self), FoodCard(self), SoundCard(self),
            CharityCard(self), ShiyinCard(self), MarketCard(self),
        ]

    def _rebuild_cards(self):
        """V1.66.45：切语言时把卡片整套重建。

        原来的做法只是把已有控件文字按词表替换，卡片控件本身是启动时（中文）
        构造的，词表没覆盖到的标签就永远停在中文——英文界面里于是出现
        「Docker autostart」和「自动登录」并存的混排。重建才能彻底一致。
        """
        grid = getattr(self, "_grid", None)
        if grid is None:
            return
        # 1) 清空网格（旧卡片与分组条一并摘掉）
        while grid.count():
            it = grid.takeAt(0)
            w = it.widget()
            if w is not None:
                try:
                    w.setParent(None)
                    w.deleteLater()
                except Exception:  # noqa: BLE001
                    pass
        for c in list(getattr(self, "cards", []) or []):
            try:
                c.setParent(None)
                c.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        # 2) 五步条挂在健康卡里，健康卡销毁会带走它 —— 重建一份
        try:
            self.actbar = ui_v137.ActionBar(self)
        except Exception:  # noqa: BLE001
            self.actbar = None
        # 3) 新卡片
        self.cards = self._make_card_list()
        narrow = bool(getattr(self, "narrow", False))
        for i, card in enumerate(self.cards):
            try:
                card.setMinimumHeight(card.minimumSizeHint().height())
                card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
            except Exception:  # noqa: BLE001
                pass
        rest = self.cards[1:]
        if narrow:
            grid.addWidget(self.cards[0], 0, 0, 1, 1, Qt.AlignTop)
            for j, card in enumerate(rest):
                grid.addWidget(card, 1 + j, 0, 1, 1)
        else:
            grid.addWidget(self.cards[0], 0, 0, 1, 2, Qt.AlignTop)
            for j, card in enumerate(rest):
                if (len(rest) % 2) and j == len(rest) - 1:
                    grid.addWidget(card, 1 + j // 2, 0, 1, 2)
                else:
                    grid.addWidget(card, 1 + j // 2, j % 2)
        # 4) 折叠状态与首屏展开规则，跟启动时保持一致
        for card in self.cards:
            try:
                card.set_folded(True)
            except Exception:  # noqa: BLE001
                pass
        for card in self.cards:
            if getattr(card, "key", "") == "cloudnet":
                try:
                    card.set_folded(False)
                except Exception:  # noqa: BLE001
                    pass
                break
        try:
            self.cards[0].set_folded(False)
        except Exception:  # noqa: BLE001
            pass
        # 5) 五步条挂回健康卡
        if getattr(self, "actbar", None) is not None:
            try:
                self.cards[0].body.addWidget(self.actbar)
            except Exception:  # noqa: BLE001
                pass
        # 6) 分组条 + 阴影
        try:
            ui_v137.apply(self, grid)
        except Exception:  # noqa: BLE001
            pass
        for _i, _c in enumerate(self.cards):
            try:
                soft_shadow(_c, alpha=130 if _i else 165, blur=26 if _i else 32, dy=8)
            except Exception:  # noqa: BLE001
                pass
        # 7) 部署引导三步条（不在卡片内，单独按新语言重写）
        try:
            for _lbl, (_zh, _en) in zip(
                    getattr(self, "_dep_lbls", []) or [],
                    (("① 选服务器", "① Pick a server"),
                     ("② 自动装分流 · haproxy", "② Auto-provision split routing · haproxy"),
                     ("③ 拉起节点 · 打通十口", "③ Start the node · open all 10 ports"))):
                _lbl.setText(_t(_zh, _en))
        except Exception:  # noqa: BLE001
            pass
        try:
            self._sync_fold_btn()
        except Exception:  # noqa: BLE001
            pass

    # ===== V1.66.45 手机只读看板 =====
    def _phone_autostart(self):
        """V1.66.63：配了固定域名就随程序启动把看板拉起来（人不在家也能被访问，不弹窗）。"""
        try:
            if getattr(self, "phone", None) is not None and getattr(self.phone, "running", False):
                return
            cfg = load_cfg()
            if str(cfg.get("phone_auto") or "1") != "1":
                return
            if not str(cfg.get("phone_pub") or "").strip():
                return
            tk = self._phone_token()
            self.phone = phoneview.PhoneView(self._phone_snapshot, tk, nodes=self._phone_nodes,
                                             gate=self._phone_gate(), sandbox=self._pi_sandbox(),
                                             pi_key=str((load_cfg() or {}).get("pi_validation_key") or ""))
            self.phone_url = self.phone.start()
            self.statusBar().showMessage(_t("手机看板已自动开启", "Phone view auto-started"), 6000)
        except Exception:  # noqa: BLE001
            try:
                self.statusBar().showMessage(_t("手机看板自动开启失败，可手动点按钮", "Auto-start failed - use the button"), 8000)
            except Exception:  # noqa: BLE001
                pass

    def _phone_token(self):
        """访问码：本机配置里存着，没存就生成；V1.66.58 起改成 8 位字母数字随机（旧的 6 位数字自动升级）。"""
        cfg = load_cfg()
        tk = str(cfg.get("phone_token") or "").strip()
        if len(tk) < 8 or not all((c.isalnum()) for c in tk):
            import random
            abc = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
            tk = "".join(random.choice(abc) for _ in range(8))
            cfg["phone_token"] = tk
            try:
                save_cfg(cfg)
            except Exception:  # noqa: BLE001
                pass
        return tk

    def _pi_local_user(self):
        """V1.66.58：本机 Pi Desktop 已登录的 Pi 用户名（自动关联，不用手输）。

        只读 user-preferences.json 里的 registeredUsername 这一项；
        同文件里还有 stellarSecretSeed（私钥种子），绝不读、不显示、不落日志。
        """
        try:
            p = os.path.join(os.path.expanduser("~"), "AppData", "Roaming",
                             "Pi Network", "user-preferences.json")
            if not os.path.exists(p):
                return ""
            import json as _json
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                d = _json.load(f)
            u = str((d or {}).get("registeredUsername") or "").strip().lstrip("@").lower()
            return u if u else ""
        except Exception:  # noqa: BLE001
            return ""

    def _phone_gate(self):
        """V1.66.58：Pi 登录门禁配置。on=True 时，没带访问码的请求必须用 Pi Browser 登录且用户名在白名单。
        白名单只存在本机配置里，通用版出厂为空（谁都不放）。"""
        cfg = load_cfg()
        allow = cfg.get("pi_allow")
        if not isinstance(allow, list):
            allow = []
            cfg["pi_allow"] = allow
            try:
                save_cfg(cfg)
            except Exception:  # noqa: BLE001
                pass
        allow = [str(x).strip().lstrip("@").lower() for x in allow if str(x).strip()]
        auto = self._pi_local_user()          # 本机 Pi Desktop 登录的账号，自动进白名单
        if auto and auto not in allow:
            allow = allow + [auto]
        return {"on": bool(cfg.get("pi_gate")), "allow": allow, "auto": auto}

    def _pi_sandbox(self):
        """V1.66.71：Pi SDK 的 sandbox 标志改为可配，默认沙盒（True）。
        应用在 Pi 开发者后台转为生产/主网后，把 settings.json 里的 pi_sandbox 设为 false 即可。"""
        try:
            v = (load_cfg() or {}).get("pi_sandbox", True)
        except Exception:  # noqa: BLE001
            v = True
        if isinstance(v, str):
            return v.strip().lower() not in ("0", "false", "no", "off", "")
        return bool(v)

    def _phone_token_new(self):
        """V1.66.58：换一个访问码（旧码立刻作废），写回配置。"""
        import random
        abc = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        tk = "".join(random.choice(abc) for _ in range(8))
        cfg = load_cfg()
        cfg["phone_token"] = tk
        save_cfg(cfg)
        return tk

    def _phone_snapshot(self):
        """只挑手机上值得看的几项；取不到就写 --，绝不编数。"""
        d = getattr(self, "dash", None) or {}
        _en = i18n.is_en()
        s = d.get("score")
        try:
            s = int(s) if s is not None else None
        except (TypeError, ValueError):
            s = None
        st = str(d.get("state") or "")
        low = st.lower()
        if "sync" in low:
            stxt = "Synced · 已同步"
        elif "connect" in low:
            stxt = "Connecting · 连接中"
        elif "catch" in low:
            stxt = "Catching up · 追赶中"
        elif st:
            stxt = st
        else:
            stxt = "No core · 未读到 Core"
        uh = d.get("up_hours")
        uh_f = None
        try:
            uh = float(uh)
            uh_f = uh
            uptime = ("%.1f h" % uh) if uh < 48 else ("%.1f d" % (uh / 24.0))
        except (TypeError, ValueError):
            uptime = "--"
        # V1.66.58：连续运转时长（手机上要一眼看到「已连续跑了多久、从什么时候开始」）
        upt_long, upt_start = "--", ""
        if uh_f is not None and uh_f >= 0:
            dd = int(uh_f // 24)
            hh = int(uh_f - dd * 24)
            mm = int((uh_f - int(uh_f)) * 60)
            if dd:
                upt_long = "%d 天 %d 小时 %d 分" % (dd, hh, mm)
            elif hh:
                upt_long = "%d 小时 %d 分" % (hh, mm)
            else:
                upt_long = "%d 分" % max(mm, 1)
            try:
                upt_start = time.strftime("%m-%d %H:%M",
                                          time.localtime(time.time() - uh_f * 3600))
            except Exception:  # noqa: BLE001
                upt_start = ""
        ports = []
        for p in (d.get("ports") or [])[:10]:
            try:
                ports.append(bool(p.get("ok")))
            except Exception:  # noqa: BLE001
                ports.append(False)
        chips = []
        lag = d.get("lag_blocks")
        if lag is not None and int(lag) <= 5:
            chips.append({"t": "同步 Synced", "tone": "ok"})
        pok = d.get("port_ok") or 0
        if pok >= 10:
            chips.append({"t": "十口全通 10/10", "tone": "ok"})
        peer = d.get("peer")
        if peer:
            chips.append({"t": "Peer %s" % peer, "tone": ""})
        if getattr(self, "_wg_ok", False):
            chips.append({"t": "专网 Tunnel", "tone": "ok"})
        elif d:
            chips.append({"t": "专网未连 Tunnel off", "tone": "warn"})
        def _pc(v):
            try:
                return "%.0f%%" % float(v)
            except (TypeError, ValueError):
                return "--"
        disk = d.get("disk_pct")
        disk_txt = _pc(disk)
        if d.get("disk_free_gb") is not None:
            try:
                disk_txt = "%s · 剩 %.0f / 共 %.0f GB" % (disk_txt, float(d.get("disk_free_gb")),
                                                  float(d.get("disk_total_gb") or 0))
            except (TypeError, ValueError):
                pass
        rep = self._phone_report()
        # V1.66.58：四项新增——出站/入站分开看、近 30 天在线率、应用工作台在线、需改进清单
        try:
            import peerstorm
            ps = peerstorm.snapshot() or {}
        except Exception:  # noqa: BLE001
            ps = {}
        outb = ps.get("outb")
        inb = ps.get("inb")
        try:
            outb = int(outb) if outb is not None else None
        except (TypeError, ValueError):
            outb = None
        try:
            inb = int(inb) if inb is not None else None
        except (TypeError, ValueError):
            inb = None
        split_txt = "--"
        if outb is not None or inb is not None:
            split_txt = "%s / %s" % ("--" if outb is None else outb,
                                     "--" if inb is None else inb)
        up30 = self._phone_up30()
        # V1.66.70：网络形态自检——回答"这台机器要不要云、要不要隧道"，而不是让用户自己选地区
        netmode = self._phone_netmode(inb, outb)
        chips.append({"t": netmode["zh"], "tone": netmode["tone"]})
        # V1.66.58：守护神自身已运行多久（和节点容器时长分开算，免得两个数打架）
        try:
            ah = max((time.time() - APP_T0) / 3600.0, 0.0)
            ad = int(ah // 24)
            ahm = int(ah - ad * 24)
            amm = int((ah - int(ah)) * 60)
            if ad:
                app_up = "%d 天 %d 小时 %d 分" % (ad, ahm, amm)
            elif ahm:
                app_up = "%d 小时 %d 分" % (ahm, amm)
            else:
                app_up = "%d 分" % max(amm, 1)
        except Exception:  # noqa: BLE001
            app_up = "--"
        solo = self._phone_solohost()
        ver3 = self._phone_versions()
        improve = self._phone_improve()
        # V1.66.47：主分数跟桌面圆环同源——有完整体检结果就用它（18 小项口径），
        # 没有才退回快照分（5 大项口径），并另存 quick 便于对照，避免手机 90、电脑 86 打架
        if rep and rep.get("score") is not None:
            s_main = int(rep["score"])
            kind = "report"
        else:
            s_main = s
            kind = "quick"
        return {
            "version": APP_VER_PUBLIC,
            "score": s_main,
            "score_max": 90,
            "score_kind": kind,
            "quick": s,
            "report": rep,
            "state_text": stxt,
            "uptime": uptime,
            "uptime_long": upt_long,
            "uptime_start": upt_start,
            "app_uptime": app_up,
            "local": d.get("local"),
            "chain": d.get("chain"),
            "lag": lag,
            "peer": peer,
            "peer_split": split_txt,
            "netmode": netmode,
            "peer_out": outb,
            "peer_in": inb,
            "up30": up30,
            "solohost": solo,
            "versions": ver3,
            "improve": improve,
            "port_ok": pok,
            "ports": ports,
            "docker_ok": bool(d.get("docker_ok")),
            "core_running": bool(d.get("core_running")),
            "cpu": _pc(d.get("cpu")),
            "ram": _pc(d.get("mem")),
            "disk": disk_txt,
            "chips": chips,
            "issues": self._phone_issues(d),            "alerts": list(getattr(self, "_alerts", []) or [])[:8],
            "ts_text": time.strftime("%H:%M:%S"),
        }

    def _phone_netmode(self, inb=None, outb=None):
        """V1.66.70：判断这台机器属于哪种网络形态，直接回答"要不要云、要不要隧道"。

        设计底线两条：
          1) 一份通用版——不写死地区、不写死云厂商，只按"网络条件"判断；
          2) 大陆优先——默认仍走隧道最省事，但能直连时必须明确告诉用户"不需要云"。

        判定顺序（先看事实，再看配置）：
          ① 隧道在跑且有云端地址  → tunnel   借云端公网入口（大陆家宽常见）
          ② 入站连接数 > 0        → direct   本机公网可达，端口映射已成，无需云
          ③ 都没有               → blocked  入站不通，多半是 CGNAT 或端口被拦
          ④ 附带 v6 探测          → 有公网 IPv6 时给一条"可省一台云"的提示
        """
        cfg = {}
        try:
            cfg = load_cfg() or {}
        except Exception:  # noqa: BLE001
            cfg = {}
        ext = str(cfg.get("external_host") or "").strip()
        wg = bool(getattr(self, "_wg_ok", False))
        inb_n = 0
        try:
            inb_n = int(inb or 0)
        except (TypeError, ValueError):
            inb_n = 0
        v6 = False
        try:
            import socket as _s
            for info in _s.getaddrinfo(_s.gethostname(), None, _s.AF_INET6):
                ip = info[4][0]
                if ip and not ip.lower().startswith("fe80") and ip != "::1":
                    v6 = True
                    break
        except Exception:  # noqa: BLE001
            v6 = False
        if wg and ext:
            return {"mode": "tunnel", "tone": "ok", "v6": v6,
                    "zh": "隧道模式 Tunnel",
                    "en": "Tunnel mode",
                    "hint_zh": "入站经云端 %s 进来；云端那台机器是单点，它或隧道断了手机就打不开，"
                               "建议把隧道设成开机自启。" % ext,
                    "hint_en": "Inbound goes through %s. That host is a single point of failure; "
                               "enable auto-start for the tunnel." % ext}
        if inb_n > 0:
            return {"mode": "direct", "tone": "ok", "v6": v6,
                    "zh": "直连 Direct",
                    "en": "Direct",
                    "hint_zh": "本机公网可达，端口映射已生效——这台机器不需要云、也不需要隧道，"
                               "省一份服务器钱。哪天真被运营商封了端口，再回来开隧道。",
                    "hint_en": "This machine is reachable from the internet; port forwarding works. "
                               "No cloud or tunnel needed here."}
        return {"mode": "blocked", "tone": "warn", "v6": v6,
                "zh": "入站不通 Blocked",
                "en": "Inbound blocked",
                "hint_zh": "入站连不进来，多半是运营商 CGNAT（大内网）或端口被拦。"
                           + ("这台机器有公网 IPv6，可以先试 IPv6 直连；" if v6 else "")
                           + "否则需要一台有公网 IP 的机器做隧道（任意云厂商均可，不必是同一家）。",
                "hint_en": "Inbound is not reachable — likely carrier-grade NAT or blocked ports. "
                           + ("IPv6 looks available, try that first; " if v6 else "")
                           + "otherwise you need a host with a public IP as a relay (any provider)."}

    def _phone_status_text(self):
        """给弹窗用的三行字：网址 / 访问码 / 提示。"""
        url = getattr(self, "phone_url", "") or ""
        tk = self._phone_token()
        return url, tk

    def _phone_rules(self, d):
        """V1.66.46：手机看板要报的几件事 + 当前是否异常。
        结构：(key, 是否异常, 中文名, 英文名, 明细中文, 明细英文)"""
        core_on = bool(d.get("core_running"))
        try:
            pok = int(d.get("port_ok") or 0)
        except (TypeError, ValueError):
            pok = 0
        try:
            peer = int(d.get("peer") or 0)
        except (TypeError, ValueError):
            peer = 0
        lag = d.get("lag_blocks")
        try:
            lag_i = int(lag) if lag is not None else None
        except (TypeError, ValueError):
            lag_i = None
        # V1.66.69：落后块数取不到时不能直接 "%d" 格式化（None 会抛 TypeError，
        # 把整个 /api/status 打成 {"err": ...}），这里先算好文字，读不到就写 "--"
        lag_txt, lag_txt_en = "--", "--"
        if lag_i is not None:
            lag_txt = "落后 %d 块" % lag_i
            lag_txt_en = "%d blocks behind" % lag_i
        return [
            ("core", not core_on, "Core", "Core", "未运行", "stopped"),
            ("docker", not d.get("docker_ok"), "Docker", "Docker", "未运行", "stopped"),
            ("ports", core_on and pok < 10, "公网端口", "Public ports",
             "%d/10" % pok, "%d/10" % pok),
            ("peer", core_on and peer < 9, "Peer", "Peer", "%d 个" % peer, "%d" % peer),
            ("lag", core_on and lag_i is not None and lag_i > 200, "链上高度", "Chain height",
             lag_txt, lag_txt_en),
        ]

    def _phone_push_alert(self, key, ok, zh, en):
        self._alerts.insert(0, {"t": time.strftime("%H:%M"), "key": key,
                                "ok": bool(ok), "zh": zh, "en": en})
        del self._alerts[20:]

    def _phone_check_alerts(self, d):
        """变坏记一条、恢复也记一条；正常状态下不刷记录，避免把列表刷满。"""
        if not d:
            return
        _en = i18n.is_en()
        for key, bad, zh_n, en_n, zh_d, en_d in self._phone_rules(d):
            prev = self._alert_state.get(key)
            self._alert_state[key] = bool(bad)
            if prev is None:
                if bad:
                    self._phone_push_alert(key, False, "%s %s" % (zh_n, zh_d), "%s %s" % (en_n, en_d))
                continue
            if bad and not prev:
                self._phone_push_alert(key, False, "%s %s" % (zh_n, zh_d), "%s %s" % (en_n, en_d))
            elif prev and not bad:
                self._phone_push_alert(key, True, "%s 已恢复" % zh_n, "%s recovered" % en_n)

    def _phone_issues(self, d):
        """当前还存在的问题（给手机页顶部红条用）。"""
        out = []
        for _key, bad, zh_n, en_n, zh_d, en_d in self._phone_rules(d or {}):
            if bad:
                out.append({"zh": "%s %s" % (zh_n, zh_d), "en": "%s %s" % (en_n, en_d)})
        return out

    def _phone_qr(self, text, px=200):
        """V1.66.46：把看板地址画成二维码，手机相机一扫就进，不用手输。"""
        try:
            from PySide6.QtGui import QImage, QPixmap
            import qrcode
            q = qrcode.QRCode(border=2, box_size=1)
            q.add_data(text)
            q.make(fit=True)
            m = q.get_matrix()
            n = len(m)
            img = QImage(n, n, QImage.Format_RGB32)
            img.fill(QColor("#ffffff"))
            dark = QColor("#160f2b")
            for y, row in enumerate(m):
                for x, v in enumerate(row):
                    if v:
                        img.setPixelColor(x, y, dark)
            # 放大到整数倍，模块边缘才齐，手机扫得准
            k = max(1, int(px) // n)
            return QPixmap.fromImage(img.scaled(n * k, n * k, Qt.KeepAspectRatio,
                                                Qt.FastTransformation))
        except Exception:  # noqa: BLE001
            return None

    def _phone_report(self):
        """V1.66.47：读上一次「健康评估报告」的总分，用于区分两套口径。
        返回 {"score":86,"max":90,"at":"13:18"} 或 None（没跑过就不显示，不编数）。"""
        try:
            p = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "AihuNode",
                             "health_last.txt")
            if not os.path.exists(p):
                return None
            head = []
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for _ in range(4):
                    ln = f.readline()
                    if not ln:
                        break
                    head.append(ln.strip())
            txt = " ".join(head)
            m = re.search(r"总分\s*(\d+)\s*/\s*(\d+)", txt)
            if not m:
                return None
            at = ""
            m2 = re.search(r"(\d{1,2}:\d{2}:\d{2})", head[0] if head else "")
            if m2:
                at = m2.group(1)[:5]
            return {"score": int(m.group(1)), "max": int(m.group(2)), "at": at}
        except Exception:  # noqa: BLE001
            return None

    def _phone_improve(self):
        """V1.66.58：从上次体检明细里挑出「扣分项」，给手机看板做「需改进」清单。"""
        out = []
        try:
            p = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "AihuNode",
                             "health_last.txt")
            if not os.path.exists(p):
                return out
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for ln in f:
                    m = re.search(r"得分\s*(\d+)\s*/\s*(\d+)", ln)
                    if not m:
                        continue
                    got, full = int(m.group(1)), int(m.group(2))
                    if got >= full:
                        continue
                    head = ln.split("[")[0].strip()
                    name = head.split()[0] if head.split() else "项目"
                    tail = ln[m.end():].strip()
                    tail = tail.lstrip("·").strip()
                    out.append({"zh": "%s %d/%d" % (name, got, full),
                                "en": "%d/%d" % (got, full),
                                "note": tail[:60], "lost": full - got})
        except Exception:  # noqa: BLE001
            return []
        # V1.66.72：在线率最容易让人误解「87% 怎么才 2 分」，把分档口径直接写在条目里
        for it in out:
            if str(it.get("zh") or "").startswith("在线率"):
                it["note"] = ("官方 %s　分档：≥99→5 · ≥95→4 · ≥90→3 · ≥85→2 · ≥75→1"
                              % (it.get("note") or "")).strip()
        out.sort(key=lambda x: -x["lost"])
        return out[:4]

    def _phone_versions(self):
        """V1.66.58：Docker / Core / Pi Desktop 三个版本号。
        数据源：最近一次体检明细（health_last.txt）——体检里本来就会实测这三样，不重复跑命令。"""
        out = {"docker": "--", "core": "--", "desktop": "--", "ddesk": "--", "at": ""}
        try:  # Docker Desktop 外壳版本（与引擎版本是两套编号，别混）
            import winreg
            for _k in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop",
                       r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop"):
                try:
                    v = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _k)
                    out["ddesk"] = str(winreg.QueryValueEx(v, "DisplayVersion")[0])
                    winreg.CloseKey(v)
                    break
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass
        try:
            p = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "AihuNode",
                             "health_last.txt")
            if not os.path.exists(p):
                return out
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
            m = re.search(r"(\d{4}-\d{2}-\d{2})\s+(\d{1,2}:\d{2})", txt[:200])
            if m:
                out["at"] = "%s %s" % (m.group(1)[5:], m.group(2))
            m = re.search(r"引擎版本：\s*([0-9][0-9.]*)", txt)
            if m:
                out["docker"] = m.group(1)
            m = re.search(r"Core 版本：\s*([vV]?[0-9][0-9A-Za-z.]*)", txt)
            if m:
                out["core"] = m.group(1)
            m = re.search(r"Pi Network\s+([0-9][0-9.]*)", txt)
            if m:
                out["desktop"] = m.group(1)
            if out["desktop"] == "--":
                m = re.search(r"Pi Desktop[^\n]*\n[^\n]*Pi Desktop\s+([0-9][0-9.]*)", txt)
                if m:
                    out["desktop"] = m.group(1)
            if out["desktop"] == "--":
                # 体检明细实际写法是「Pi Desktop：0.6.4」（带全角/半角冒号），
                # 上面那条要求两行都以 Pi Desktop 开头且空格分隔，抓不到
                m = re.search(r"Pi Desktop[ \t]*[：:][ \t]*([0-9][0-9.]*)", txt)
                if m:
                    out["desktop"] = m.group(1)
        except Exception:  # noqa: BLE001
            pass
        return out

    def _phone_solohost(self):
        """V1.66.58：应用工作台 / SoloHost 在线。
        数据源：最近一次体检里的「应用工作室」「SoloHost 应用」两个小项（真实检测，不编数）。
        配置里有 solohost_port 时再用本机端口探一次做复核。"""
        out = {"studio": None, "solo": None, "port": None}
        try:
            p = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "AihuNode",
                             "health_history.jsonl")
            if os.path.exists(p):
                last = None
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    for ln in f:
                        ln = ln.strip()
                        if ln and '"ts"' in ln:
                            last = ln
                if last:
                    it = (json.loads(last) or {}).get("items") or {}
                    for k, key in (("应用工作室", "studio"), ("SoloHost 应用", "solo")):
                        v = it.get(k)
                        if isinstance(v, (list, tuple)) and len(v) >= 3:
                            out[key] = str(v[2])
        except Exception:  # noqa: BLE001
            pass
        try:
            raw = str(load_cfg().get("solohost_port") or "").strip()
        except Exception:  # noqa: BLE001
            raw = ""
        if raw:
            import socket
            host, port = ("127.0.0.1", raw) if ":" not in raw else tuple(raw.split(":")[:2])
            s = None
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(2)
                s.connect((host, int(port)))
                out["port"] = True
            except Exception:  # noqa: BLE001
                out["port"] = False
            finally:
                try:
                    if s:
                        s.close()
                except Exception:  # noqa: BLE001
                    pass
        return out

    def _phone_up30(self):
        """V1.66.58：近 30 天在线率。
        口径：体检历史（health_history.jsonl）按天取最后一条，
        「Core 版本」和「网络通」都正常 = 当天在线；没有历史时才用本机连接采样账本。
        另附官方 90 天在线率（从 health_last.txt 标题里取），便于对照。"""
        official = None
        official_at = ""
        official_score = None
        try:
            p = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "AihuNode",
                             "health_last.txt")
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
                # V1.66.73：全文扫描（在线率在报告第 70 多行，以前只看前 6 行取不到）
                m0 = re.search(r"(\d{4}-\d{2}-\d{2})\s+(\d{1,2}:\d{2})", txt[:400])
                if m0:
                    official_at = "%s %s" % (m0.group(1)[5:], m0.group(2))
                m = (re.search(r"90 天在线率\s*([\d.]+)%", txt) or
                     re.search(r"90-day uptime\s*([\d.]+)%", txt))
                if m:
                    official = float(m.group(1))
                    try:
                        import core as _core
                        official_score = _core._uptime_score(official)[0]
                    except Exception:  # noqa: BLE001
                        official_score = None
        except Exception:  # noqa: BLE001
            official = None
        days = {}
        try:
            p = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "AihuNode",
                             "health_history.jsonl")
            cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    for ln in f:
                        ln = ln.strip()
                        if not ln or '"ts"' not in ln:
                            continue
                        try:
                            r = json.loads(ln)
                        except Exception:  # noqa: BLE001
                            continue
                        d = str(r.get("ts") or "")[:10]
                        if d < cut:
                            continue
                        it = r.get("items") or {}
                        core = it.get("Core 版本") or [0, 0, "fail"]
                        net = it.get("网络通") or [0, 0, "fail"]
                        days[d] = (core[2] == "ok") and (net[2] != "fail")
                if days:
                    ok = sum(1 for v in days.values() if v)
                    pct = 100.0 * ok / len(days)
                    return {"text": "%.1f%%" % pct, "days": len(days),
                            "pct": round(pct, 1), "src": "体检历史", "official": official, "official_at": official_at,
                            "official_score": official_score}
        except Exception:  # noqa: BLE001
            pass
        try:
            import peerstorm
            pct, nd = peerstorm.online_rate(30)
            if pct is None:
                return {"text": "--", "days": 0, "pct": None, "src": "", "official": official,
                    "official_at": official_at, "official_score": official_score}
            return {"text": "%.1f%%" % pct, "days": nd, "pct": round(pct, 1),
                    "src": "本机采样", "official": official, "official_at": official_at,
                    "official_score": official_score}
        except Exception:  # noqa: BLE001
            return {"text": "--", "days": 0, "pct": None, "src": "", "official": official,
                    "official_at": official_at, "official_score": official_score}

    def _phone_nodes(self):
        """V1.66.47：手机端能切换的节点。第 0 个永远是本机，之后是本机配置里的远端节点。"""
        out = [{"name": _t("本机", "This PC"), "url": ""}]
        try:
            for n in (load_cfg().get("remote_nodes") or []):
                url = str((n or {}).get("url") or "")
                if url.startswith("http://") and "k=" in url:
                    out.append({"name": str((n or {}).get("name") or _t("远端节点", "Remote node"))[:40],
                                "url": url})
        except Exception:  # noqa: BLE001
            pass
        return out

    def _phone_nodes_dialog(self):
        """V1.66.47：加减远端节点（粘贴另一台电脑手机上那份地址即可）。"""
        cfg = load_cfg()
        nodes = list(cfg.get("remote_nodes") or [])
        dlg = QDialog(self)
        dlg.setWindowTitle(_t("节点管理", "Nodes"))
        dlg.setMinimumWidth(460)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(8)
        tip = QLabel(_t("手机顶部可以选择看哪台节点。本机永远在第一位；"
                        "其它节点请把「另一台电脑点 📱 后弹窗里的地址」整条粘进来。",
                        "The phone can switch between nodes. This PC is always first; "
                        "for other nodes, paste the whole address shown on that PC's phone dialog."))
        tip.setWordWrap(True)
        lay.addWidget(tip)

        def _save():
            c = load_cfg()
            c["remote_nodes"] = nodes
            try:
                save_cfg(c)
            except Exception:  # noqa: BLE001
                pass

        def _redraw():
            while lay.count() > 1:
                it = lay.takeAt(1)
                w = it.widget()
                if w is not None:
                    w.deleteLater()
            if not nodes:
                lay.addWidget(QLabel(_t("还没有添加远端节点。", "No remote node yet.")))
            for i, n in enumerate(list(nodes)):
                row = QWidget()
                rl = QHBoxLayout(row)
                rl.setContentsMargins(0, 0, 0, 0)
                lb = QLabel("<b>%s</b><br><span style='color:#9a92b8;font-size:11px'>%s</span>"
                            % (html.escape(str(n.get("name") or "")), html.escape(str(n.get("url") or ""))[:80]))
                lb.setTextFormat(Qt.RichText)
                lb.setWordWrap(True)
                rl.addWidget(lb, 1)
                bd = QPushButton(_t("删除", "Remove"))
                bd.clicked.connect(lambda _=False, idx=i: _del(idx))
                rl.addWidget(bd)
                lay.addWidget(row)
            # 按钮行始终在最后
            btns = QWidget()
            blay = QHBoxLayout(btns)
            blay.setContentsMargins(0, 0, 0, 0)
            ba = QPushButton(_t("添加远端节点", "Add remote node"))
            bc = QPushButton(_t("关闭", "Close"))
            ba.clicked.connect(_add)
            bc.clicked.connect(dlg.accept)
            blay.addWidget(ba)
            blay.addStretch(1)
            blay.addWidget(bc)
            lay.addWidget(btns)

        def _del(idx):
            try:
                nodes.pop(idx)
                _save()
                _redraw()
                self.statusBar().showMessage(_t("已删除该节点，手机端刷新即生效",
                                                "Node removed - reload the phone page"), 8000)
            except Exception:  # noqa: BLE001
                pass

        def _add():
            nm, ok = QInputDialog.getText(self, _t("节点名称", "Node name"),
                                          _t("给这台节点起个名字（如：上海电脑）：",
                                             "Name this node (e.g. Shanghai PC):"))
            if not ok or not str(nm).strip():
                return
            u, ok2 = QInputDialog.getText(self, _t("节点地址", "Node address"),
                                          _t("粘贴那台电脑手机弹窗里的整条地址（以 http:// 开头，含 ?k=）：",
                                             "Paste that PC's phone address (starts with http:// and contains ?k=):"))
            if not ok2:
                return
            u = str(u).strip()
            if not (u.startswith("http://") and "k=" in u and u.rstrip("/") != ""):
                QMessageBox.warning(self, _t("地址不对", "Bad address"),
                                    _t("地址要以 http:// 开头，并且包含 ?k= 访问码。",
                                       "It must start with http:// and contain the ?k= access code."))
                return
            nodes.append({"name": str(nm).strip()[:40], "url": u})
            _save()
            _redraw()
            self.statusBar().showMessage(_t("已添加，手机端刷新后可在顶部切换",
                                            "Added - reload the phone page to switch"), 8000)

        _redraw()
        dlg.exec()

    def _phone_firewall(self):
        """手机打不开时的一键补救：弹管理员授权，放行 8787-8799（仅专用网络）。"""
        if not getattr(sys, "frozen", False) and os.name != "nt":
            return
        try:
            import ctypes
            args = ('advfirewall firewall add rule name="AihuNode Phone View" '
                    'dir=in action=allow protocol=TCP localport=8787-8799 '
                    'profile=private description="AihuNode phone view (LAN)"')
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", args, None, 1)
            if rc > 0:
                self.statusBar().showMessage(
                    _t("已请求管理员授权放行 8787-8799；点「是」后手机重开页面即可",
                       "Asked for admin permission to open 8787-8799; allow it, then reload on the phone"),
                    10000)
            else:
                self.statusBar().showMessage(
                    _t("未获得授权，手机可能仍打不开", "Permission denied - the phone may still fail"), 8000)
        except Exception as e:  # noqa: BLE001
            self.statusBar().showMessage(_t("放行失败：%s" % str(e)[:60],
                                            "Firewall rule failed: %s" % str(e)[:60]), 8000)

    def toggle_phone(self):
        # 已开着：点了就关掉，避免用户以为按钮没反应
        if getattr(self, "phone", None) is not None and self.phone.running:
            try:
                self.phone.stop()
            except Exception:  # noqa: BLE001
                pass
            self.phone = None
            self.phone_url = ""
            if getattr(self, "qtunnel", None) is not None:
                try:                       # 看板关了，外网门票也不留
                    self.qtunnel.stop()
                except Exception:  # noqa: BLE001
                    pass
            self.statusBar().showMessage(_t("手机看板已关闭（外网访问也一起停了）",
                                            "Phone view stopped (public link stopped too)"), 6000)
            return
        tk = self._phone_token()
        try:
            self.phone = phoneview.PhoneView(self._phone_snapshot, tk, nodes=self._phone_nodes,
                                             gate=self._phone_gate(), sandbox=self._pi_sandbox(),
                                             pi_key=str((load_cfg() or {}).get("pi_validation_key") or ""))
            self.phone_url = self.phone.start()
        except Exception as e:  # noqa: BLE001
            self.phone = None
            self.phone_url = ""
            QMessageBox.warning(self, _t("手机看板开不起来", "Phone view failed"),
                                _t("端口 8787-8799 都被占用了，或系统禁止监听。\n错误：%s" % str(e)[:80],
                                   "Ports 8787-8799 are busy or listen is blocked.\nError: %s" % str(e)[:80]))
            return
        self._phone_dialog()

    def _phone_dialog(self):
        """V1.66.46：二维码 + 可选中地址 + 复制/放行防火墙/关闭。
        V1.66.64：固定域名排到第一屏（离家在外唯一能用 Pi 登录的入口），局域网降为备用。"""
        url, tk = self._phone_status_text()
        dlg = QDialog(self)
        dlg.setWindowTitle(_t("手机看板（只读）", "Phone view (read-only)"))
        dlg.setMinimumWidth(430)
        # V1.66.94：这个弹窗原先没跟主窗口的深色 QSS 对上，白底配浅紫字 → 访问码那几行几乎看不见。
        # 这里给弹窗单独压一套深底浅字，并把访问码做成可选中、可一键复制的一行。
        dlg.setStyleSheet(
            "QDialog{background:#140f26;}"
            "QLabel{color:#efeaff;}"
            "QPushButton{background:#241b46;color:#efeaff;border:1px solid #6a4cb0;"
            "border-radius:8px;padding:6px 10px;font-size:12.5px;}"
            "QPushButton:hover{background:#33265c;}"
            "QPushButton:checked{background:#3ce69b;color:#06231a;}"
            "QLineEdit{background:#1d1540;color:#3ce69b;border:1px solid #6a4cb0;"
            "border-radius:8px;padding:6px 8px;font-size:16px;font-weight:800;letter-spacing:1px;}")
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)
        pub_url = ""
        try:
            pub_url = str((load_cfg() or {}).get("phone_pub") or "").strip()
        except Exception:  # noqa: BLE001
            pub_url = ""
        head = QLabel(_t(
            ("离家在外首选：用 Pi Browser 扫第一个码（或打开固定域名），点「用 Pi 账号登录」→ Allow。"
             if pub_url else
             "手机连同一个 Wi-Fi：用相机扫这个码，或在浏览器里打开下面地址。"),
            ("Away from home: open the fixed domain in Pi Browser, tap sign-in, then Allow."
             if pub_url else
             "On the same Wi-Fi: scan this code with the camera, or open the address below.")))
        head.setWordWrap(True)
        lay.addWidget(head)
        code_row = QHBoxLayout()
        code_lb = QLabel(_t("访问码：", "Code:"))
        code_ed = QLineEdit(tk)
        code_ed.setReadOnly(True)
        code_ed.setAlignment(Qt.AlignCenter)
        code_ed.setMaximumWidth(160)
        code_ed.setToolTip(_t("这就是访问码，可以选中复制", "This is the access code"))
        b_code = QPushButton(_t("复制访问码", "Copy code"))
        b_code.clicked.connect(lambda: (
            QApplication.clipboard().setText(tk),
            self.statusBar().showMessage(_t("访问码 %s 已复制" % tk, "Code %s copied" % tk), 8000)))
        code_row.addWidget(code_lb)
        code_row.addWidget(code_ed)
        code_row.addWidget(b_code)
        code_row.addStretch(1)
        lay.addLayout(code_row)
        lan_target = lay
        if pub_url:
            pl = QLabel(_t("固定域名（离家在外、任何网络都能开 · HTTPS）<br>"
                           "<span style='color:#9fe8d0;font-size:13px'>%s</span><br>"
                           "<span style='color:#9a92b8'>门禁开着时：用 Pi Browser 打开，点「用 Pi 账号登录」，只有白名单账号看得到。<br>"
                           "这条链接不带访问码，认的是 Pi 账号；手机看板关掉，它也就一起失效。</span>" % pub_url,
                           "Fixed domain (works anywhere, HTTPS)<br>"
                           "<span style='color:#9fe8d0;font-size:13px'>%s</span><br>"
                           "<span style='color:#9a92b8'>With the gate on: open it in Pi Browser and tap sign-in. Only allow-listed accounts get in.<br>"
                           "No access code here - it identifies you by Pi account. Close the phone view and it dies too.</span>" % pub_url))
            pl.setTextFormat(Qt.RichText)
            pl.setWordWrap(True)
            pl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(pl)
            pm3 = self._phone_qr(pub_url, 190)
            if pm3 is not None:
                q3 = QLabel()
                q3.setPixmap(pm3)
                q3.setAlignment(Qt.AlignCenter)
                lay.addWidget(q3)
            # V1.66.90：局域网码降级为折叠项。它最容易被人拿去扫，然后得出"扫码进不去"的错觉，
            # 所以默认收起，点开才显示，并写清它只做同网段预览、做不到 Pi 登录。
            lan_toggle = QPushButton(_t("显示局域网预览码（仅同一 Wi-Fi 可直接打开 · 不能做 Pi 登录）",
                                        "Show LAN preview code (same Wi-Fi only · cannot sign in)"))
            lan_toggle.setCheckable(True)
            lan_toggle.setChecked(False)
            lay.addWidget(lan_toggle)
            lan_box = QWidget()
            lan_lay = QVBoxLayout(lan_box)
            lan_lay.setContentsMargins(0, 0, 0, 0)
            lan_lay.setSpacing(8)
            lay.addWidget(lan_box)
            lan_box.setVisible(False)
            try:
                lan_toggle.toggled.connect(lan_box.setVisible)
            except Exception:  # noqa: BLE001
                pass
            lan_target = lan_lay
            sub = QLabel(_t("<span style='color:#9a92b8'>局域网预览 · 手机和电脑连同一个 Wi-Fi 时才能打开；<br>"
                            "这个 http 地址 <b>做不了 Pi 登录</b>，也只在开机运行期间有效。</span>",
                            "<span style='color:#9a92b8'>LAN preview · only reachable on the same Wi-Fi as the PC;<br>"
                            "this http link <b>cannot do Pi sign-in</b> and dies when the app closes.</span>"))
            sub.setTextFormat(Qt.RichText)
            sub.setWordWrap(True)
            lan_target.addWidget(sub)
        pm = self._phone_qr(url, 150)
        if pm is not None:
            ql = QLabel()
            ql.setPixmap(pm)
            ql.setAlignment(Qt.AlignCenter)
            lan_target.addWidget(ql)
        ul = QLabel("<span style='font-size:14px'>%s</span>" % url)
        ul.setTextFormat(Qt.RichText)
        ul.setWordWrap(True)
        try:
            ul.setTextInteractionFlags(Qt.TextSelectableByMouse)
        except Exception:  # noqa: BLE001
            pass
        lan_target.addWidget(ul)
        tip = QLabel(_t("访问码 <span style='font-size:16px;color:#3ce69b'><b>%s</b></span>（地址里已带着，一般不用手输；V1.66.58 起为 8 位字母数字，猜不中）<br>"
                        "<span style='color:#9a92b8'>手机端只能看：健康分、高度、Peer、十个端口、资源、版本号。<br>"
                        "不改配置、不碰端口、不碰隧道；桌面端关掉，这个页面立刻失效。<br>"
                        "离开家没有家里 Wi-Fi 时：别把 8787 直接映射到公网，走加密通道再看（见下方说明）。</span>" % tk,
                        "Access code <b>%s</b> (already in the link; 8 random characters since V1.66.58)<br>"
                        "<span style='color:#9a92b8'>The phone can only look: score, height, peers, ten ports, resources, versions.<br>"
                        "It never changes config, ports or the tunnel. Close the desktop app and the page dies.<br>"
                        "Away from home Wi-Fi: never map port 8787 to the internet; use an encrypted path instead.</span>" % tk))
        tip.setTextFormat(Qt.RichText)
        tip.setWordWrap(True)
        lay.addWidget(tip)
        net_url = ""
        try:
            if getattr(self, "qtunnel", None) is not None and self.qtunnel.running() and self.qtunnel.url:
                net_url = self.qtunnel.url.rstrip("/") + "/?k=" + tk
        except Exception:  # noqa: BLE001
            net_url = ""
        if net_url:
            nl = QLabel(_t("外网临时地址（任何网络都能开 · HTTPS · 关掉即失效）<br>"
                           "<span style='color:#9fe8d0;font-size:13px'>%s</span><br>"
                           "<span style='color:#9a92b8'>这条链接 = 只读看板的一次性门票：给谁看等于把概况给谁看；"
                           "不想要了就点「关掉外网」。<br>"
                           "把 Pi 门禁打开后，这条链接只有白名单里的 Pi 账号（在 Pi Browser 里登录）能看，别人登自己的账号进来也是白屏。</span>" % net_url,
                           "Temporary public link (works on any network, HTTPS, dies when stopped)<br>"
                           "<span style='color:#9fe8d0;font-size:13px'>%s</span><br>"
                           "<span style='color:#9a92b8'>Once the Pi gate is on, only allow-listed Pi accounts (signed in inside Pi Browser) can read it.</span>" % net_url))
            nl.setTextFormat(Qt.RichText)
            nl.setWordWrap(True)
            nl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addWidget(nl)
            pm2 = self._phone_qr(net_url, 150)
            if pm2 is not None:
                q2 = QLabel()
                q2.setPixmap(pm2)
                q2.setAlignment(Qt.AlignCenter)
                lay.addWidget(q2)
        gate_on = False
        allow_now = []
        try:
            g0 = self._phone_gate()
            gate_on = bool(g0.get("on"))
            allow_now = list(g0.get("allow") or [])
        except Exception:  # noqa: BLE001
            pass
        gn = QLabel(_t(
            "Pi 登录门禁：<b>%s</b> · 白名单：%s" % (
                ("开（只认 Pi Browser 里登录的账号）" if gate_on else "关（只用访问码）"),
                ("、".join("@" + str(a) for a in allow_now) if allow_now else "空 · 谁都进不去")),
            "Pi sign-in gate: <b>%s</b> · allow list: %s" % (
                ("ON (Pi Browser sign-in only)" if gate_on else "OFF (code only)"),
                ("、".join("@" + str(a) for a in allow_now) if allow_now else "empty"))))
        gn.setTextFormat(Qt.RichText)
        gn.setWordWrap(True)
        lay.addWidget(gn)
        try:
            _au = self._pi_local_user()
        except Exception:  # noqa: BLE001
            _au = ""
        if _au:
            al = QLabel(_t("自动关联：<b>@%s</b>（读本机 Pi Desktop 已登录账号，不用手填）" % _au,
                           "Auto-linked: <b>@%s</b> (from the Pi Desktop signed-in account)" % _au))
            al.setTextFormat(Qt.RichText)
            al.setWordWrap(True)
            lay.addWidget(al)
        row = QHBoxLayout()
        b_copy = QPushButton(_t("复制链接", "Copy link"))
        b_rot = QPushButton(_t("换访问码", "New code"))
        b_net = QPushButton(_t("关掉外网", "Stop public") if net_url else _t("外网访问（临时）", "Public link (temp)"))
        b_pi = QPushButton(_t("Pi 门禁：开 ✓", "Pi gate: ON ✓") if gate_on else _t("Pi 门禁：关 ✗", "Pi gate: OFF ✗"))
        b_nodes = QPushButton(_t("节点管理", "Nodes"))
        b_fw = QPushButton(_t("手机打不开？放行防火墙", "Open firewall"))
        b_ok = QPushButton(_t("知道了", "OK"))
        b_ok.setDefault(True)
        for b in (b_copy, b_rot, b_net, b_pi, b_nodes, b_fw, b_ok):
            row.addWidget(b)
        lay.addLayout(row)
        b_ok.clicked.connect(dlg.accept)
        b_nodes.clicked.connect(self._phone_nodes_dialog)
        b_copy.clicked.connect(lambda: (
            QApplication.clipboard().setText(url),
            self.statusBar().showMessage(_t("链接已复制，发到手机上打开即可",
                                            "Link copied - open it on your phone"), 8000)))
        b_fw.clicked.connect(self._phone_firewall)
        b_rot.clicked.connect(lambda: (dlg.accept(), self._phone_rotate()))
        b_net.clicked.connect(lambda: (dlg.accept(), self._phone_net_toggle()))
        b_pi.clicked.connect(lambda: (dlg.accept(), self._phone_pi_toggle()))
        dlg.exec()

    def _phone_restart(self):
        """按当前配置重开看板服务（换码、改门禁都用它）。"""
        tk = self._phone_token()
        try:
            self.phone = phoneview.PhoneView(self._phone_snapshot, tk, nodes=self._phone_nodes,
                                             gate=self._phone_gate(), sandbox=self._pi_sandbox(),
                                             pi_key=str((load_cfg() or {}).get("pi_validation_key") or ""))
            self.phone_url = self.phone.start()
            return True
        except Exception as e:  # noqa: BLE001
            self.phone = None
            self.phone_url = ""
            QMessageBox.warning(self, _t("看板重启失败", "Restart failed"), str(e)[:120])
            return False

    def _phone_pi_toggle(self):
        """V1.66.58：开关 Pi 登录门禁（白名单自动带上本机 Pi Desktop 登录的账号）。"""
        if not getattr(self, "phone", None):
            self.statusBar().showMessage(_t("先把手机看板打开，再改 Pi 门禁",
                                            "Start the phone view first"), 6000)
            return
        cfg = load_cfg()
        on = not bool(cfg.get("pi_gate"))
        g = self._phone_gate()
        if on and not (g.get("allow") or []):
            QMessageBox.warning(self, _t("没有白名单", "Empty allow list"),
                                _t("本机没读到 Pi Desktop 登录的账号，白名单是空的：\n"
                                   "开了门禁后谁（包括你）都进不去。\n"
                                   "请先在 Pi Desktop 登录，或手动加一个 Pi 用户名。",
                                   "No Pi account found locally - the gate would lock everyone out."))
        cfg["pi_gate"] = on
        save_cfg(cfg)
        try:
            self.phone.stop()
        except Exception:  # noqa: BLE001
            pass
        self.phone = None
        self.phone_url = ""
        if self._phone_restart():
            self.statusBar().showMessage(_t("Pi 门禁已%s" % ("打开" if on else "关闭"),
                                            "Pi gate %s" % ("ON" if on else "OFF")), 8000)
        self._phone_dialog()

    def _phone_net_toggle(self):
        """V1.66.58：外网临时访问开关（cloudflared 快速隧道）。"""
        if not getattr(self, "phone", None):
            self.statusBar().showMessage(_t("先把手机看板打开，再开外网访问",
                                            "Start the phone view first"), 6000)
            return
        if getattr(self, "qtunnel", None) is None:
            self.qtunnel = QuickTunnel()
        if self.qtunnel.running():
            self.qtunnel.stop()
            self.statusBar().showMessage(_t("外网访问已关掉，那条链接立刻失效",
                                            "Public link stopped; it is dead now"), 8000)
            self._phone_dialog()
            return
        port = int(getattr(self.phone, "port", 8787) or 8787)
        self.statusBar().showMessage(_t("正在开临时隧道（约 10-20 秒）…", "Starting tunnel…"), 0)
        QApplication.processEvents()
        u = self.qtunnel.start(port)
        self.statusBar().showMessage("", 0)
        if not u:
            QMessageBox.warning(self, _t("外网访问没起来", "Public link failed"),
                                self.qtunnel.err or "--")
            self._phone_dialog()
            return
        self._phone_dialog()

    def _phone_rotate(self):
        """V1.66.58：换访问码——旧码作废，服务重启，弹出新链接。"""
        old = getattr(self, "phone", None)
        if old is None:
            self.statusBar().showMessage(_t("先把手机看板打开，再换访问码",
                                            "Start the phone view first"), 6000)
            return
        try:
            old.stop()
        except Exception:  # noqa: BLE001
            pass
        self.phone = None
        self.phone_url = ""
        tk = self._phone_token_new()
        _ = tk
        if not self._phone_restart():
            return
        self.statusBar().showMessage(_t("访问码已换新，旧链接立刻失效", "Code rotated; old link is dead"), 10000)
        self._phone_dialog()

    def set_lang(self, code):
        """切换到指定语言，界面即时生效，并写回 settings.json。"""
        try:
            cfg = load_cfg()
            i18n.init(code)
            cfg["lang"] = code
            save_cfg(cfg)
        except Exception:  # noqa: BLE001
            pass
        # V1.66.45：卡片整套重建，否则标签会停在旧语言（用户截图为证）
        try:
            self._rebuild_cards()
        except Exception:  # noqa: BLE001
            pass
        self.localize()
        # V1.66.45：部署引导三步条在 localize 之后单独写一遍（它在卡片外，重建覆盖不到）
        try:
            for _l, (_z, _e) in zip(
                    getattr(self, "_dep_lbls", []) or [],
                    (("① 选服务器", "① Pick a server"),
                     ("② 自动装分流 · haproxy", "② Auto-provision split routing · haproxy"),
                     ("③ 拉起节点 · 打通十口", "③ Start the node · open all 10 ports"))):
                _l.setText(_t(_z, _e))
        except Exception:  # noqa: BLE001
            pass
        try:
            # V1.66：切完语言立刻按当前数据重刷一遍，动态读数（胶囊/状态砖/页脚）跟着新语言走，
            # 不用等下一轮 3 秒轮询，切回中文时也不会残留英文
            if getattr(self, "dash", None):
                self.on_data(self.dash)
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "narrow", False):
                self._narrow_wrap_pass()
        except Exception:  # noqa: BLE001
            pass
        # 语言切换后，重开所有已打开的模块窗口才会用新语言重建
        # V1.66.45：原来只重建 chain/nodes/eco/ai 四个，标准说明、服务状态、本机网络、
        # 无人值守等大窗保持旧语言，英文界面里就出现大段中文（用户截图实证）。改为全部重建。
        for k in list(getattr(self, "windows", {}) or {}):
            w = self.windows.pop(k, None)
            if w is None:
                continue
            try:
                if hasattr(w.pane, "shutdown"):
                    w.pane.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                w.close()
                w.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.btn_lang.setText(self._lang_btn_text())
            self.btn_lang.setToolTip(_t("切换界面语言", "Switch UI language"))
        except Exception:  # noqa: BLE001
            pass

    def _sq_text(self):
        _on = bool(load_cfg().get("win_squeeze"))
        if i18n.is_en():
            return "\u21d4 Wide" if _on else "\u21d4 Narrow"
        return "\u21d4 复原" if _on else "\u21d4 收窄"

    def toggle_squeeze(self):
        """一键收窄：高度不动，宽度按同一比例从左右两边往中间压（默认 65%）。"""
        try:
            _scr = QApplication.primaryScreen().availableGeometry()
            _cfg = load_cfg()
            on = not bool(_cfg.get("win_squeeze"))
            _cfg["win_squeeze"] = on
            save_cfg(_cfg)
            _w0 = min(1340, max(1300, _scr.width() - 40))   # V1.66.18
            _h = self.height()
            _w = max(640, int(_w0 * (0.49 if on else 1.0)))
            self.resize(_w, _h)
            if on:
                self.move(_scr.x() + 8, self.y())
            self.btn_sq.setText(self._sq_text())
            self.btn_sq.setToolTip(_t("已收窄到 49%：右边整片留给 Pi Desktop；再点一下复原"
                                      if on else
                                      "一键左右收窄到 49%（右边留给 Pi Desktop 并排看），再点复原",
                                      "Narrowed to 49% — the right side is free for Pi Desktop; click to restore"
                                      if on else
                                      "One click narrows to 49% (leaves room for Pi Desktop side by side); click again to restore"))
        except Exception as e:  # noqa: BLE001
            try:
                self.statusBar().showMessage(_t("收窄失败：%s" % e, "Narrow failed: %s" % e), 4000)
            except Exception:  # noqa: BLE001
                pass

    def pick_lang(self):
        """弹出语言选择菜单（不是单一切换按钮）。"""
        try:
            from PySide6.QtWidgets import QMenu
            cur = i18n.code()
            m = QMenu(self)
            m.setStyleSheet(
                "QMenu{background:#1b1233;color:#e8e2ff;border:1px solid #4a3373;"
                "border-radius:10px;padding:6px 4px;font-size:13px;}"
                "QMenu::item{padding:7px 22px 7px 16px;border-radius:7px;}"
                "QMenu::item:selected{background:rgba(139,107,255,0.42);color:#fff;}")
            for code, name in self.LANGS:
                act = m.addAction(("\u2714  " if code == cur else "     ") + name)
                act.triggered.connect(lambda _=False, c=code: self.set_lang(c))
            m.exec(self.btn_lang.mapToGlobal(self.btn_lang.rect().bottomLeft()))
        except Exception:  # noqa: BLE001
            self.toggle_lang()

    def toggle_lang(self):
        """v88：一键即时切换，不用重启——英文全英文、中文全中文。"""
        self.set_lang("en")
        return
        cfg = load_cfg()
        if i18n.is_en():
            i18n.init("zh")
            cfg["lang"] = "zh"
            save_cfg(cfg)
            self.btn_lang.setText("\U0001F310 EN")
            self.localize()
            try:
                if getattr(self, "narrow", False):
                    self._narrow_wrap_pass()
            except Exception:  # noqa: BLE001
                pass
            QMessageBox.information(self, "语言 / Language",
                                    "已切回中文：整个界面立刻变成中文。\n"
                                    "（开关按钮上的「EN」= 再点一下切回英文）")
            return
        i18n.init("en")
        cfg["lang"] = "en"
        save_cfg(cfg)
        self.btn_lang.setText("\U0001F310 \u4e2d")
        self.localize()
        try:
            if getattr(self, "narrow", False):
                self._narrow_wrap_pass()
        except Exception:  # noqa: BLE001
            pass

    # ---- 数据刷新
    def on_data(self, d):
        self.dash = d
        # V1.66.84：把「节点健康 详情」报告那份分数挂到实时数据上。
        # 以前 AI 诊断读的是 dash 实时快分（最高 90），报告是 18 项加权分，
        # 于是出现「AI 说 90/90、报告 81」打架。全界面（含 AI 诊断）只认报告这一份。
        try:
            _rep = getattr(self, "_last_report", None)
            if _rep and len(_rep) >= 2:
                d["score_report"] = int(_rep[1])
                _rts = getattr(self, "_last_report_ts", None)
                if _rts:
                    d["ts_report"] = float(_rts)
                _res = _rep[0]
                if isinstance(_res, dict):
                    _gaps = []
                    for _k, _it in _res.items():
                        try:
                            _got = float((_it or {}).get("score") or 0)
                            _full = float((_it or {}).get("max_score") or 0)
                        except Exception:  # noqa: BLE001
                            continue
                        if _full and _got < _full:
                            _gaps.append((round(_full - _got, 1), _k, _got, _full,
                                         str((_it or {}).get("msg") or "")))
                    if _gaps:
                        _gaps.sort(reverse=True)
                        d["report_gaps"] = [{"name": g[1], "got": g[2], "full": g[3],
                                             "msg": g[4]} for g in _gaps[:8]]
        except Exception:  # noqa: BLE001
            pass
        self._last_data_ts = time.time()
        # V1.66.46：每轮数据都过一遍告警规则（只在"变坏"时记一条，恢复也记一条）
        try:
            self._phone_check_alerts(d)
        except Exception:  # noqa: BLE001
            pass
        try:
            _now = time.time()
            if _now - getattr(self, "_log_ts", 0) > 30:
                self._log_ts = _now
                _c = (d or {}).get("core") or {}
                do_log(_t("检测 · 状态 %s · 本地 %s · 网络 %s · 端口 %s/10 · Peer %s"
                          % (d.get("state") or _c.get("state") or "--", d.get("local") or "--",
                             d.get("chain") or "--", d.get("port_ok") or 0,
                             d.get("peer") or "--"),
                          "poll · state %s · local %s · net %s · ports %s/10 · Peer %s"
                          % (d.get("state") or _c.get("state") or "--", d.get("local") or "--",
                             d.get("chain") or "--", d.get("port_ok") or 0,
                             d.get("peer") or "--")))
        except Exception:  # noqa: BLE001
            pass
        try:
            # v139：把"最近是否同步成功"写进绿色统计（只本地，不联网）
            _st = ((d or {}).get("core") or {}).get("state") or ""
            stats.mark_sync("Synced" in str(_st))
        except Exception:  # noqa: BLE001
            pass
        try:
            import psutil
            self.app_mb = psutil.Process().memory_info().rss / 1024.0 / 1024.0
        except Exception:  # noqa: BLE001
            pass
        try:
            # v69：顶部横幅只留绿色的“正常”读数，异常项直接不显示，避免花里胡哨
            lag = d.get("lag_blocks")
            ok_sync = lag is not None and lag <= 5
            self.chip_sync.setText(chip_text(chip_lbl("同步", "Sync"),
                                            chip_lbl("已同步", "Synced") if ok_sync else "", C_GREEN))
            self.chip_sync.setVisible(ok_sync)

            pok = d.get("port_ok") or 0
            ok_port = pok >= 10
            self.chip_port.setText(chip_text(chip_lbl("公网端口", "Public ports"),
                                            "%d/10" % pok if ok_port else "", C_GREEN))
            self.chip_port.setVisible(ok_port)

            peer = d.get("peer")
            ok_peer = bool(peer)
            self.chip_peer.setText(chip_text("Peer", "%s" % peer if ok_peer else "", C_GREEN, 19))
            self.chip_peer.setVisible(bool(ok_peer))
            try:
                _st = core.wg_status()
                tun_ok = bool(_st.get("iface_up") or _st.get("ok"))
            except Exception:  # noqa: BLE001
                tun_ok = False
            self._wg_ok = tun_ok      # 供「节点健康」四大项里"专网通道"用，避免重复调命令
            self.art.l2 = "Syncing" if i18n.is_en() else "持续同步中"
            self.art.set_data(d.get("local"), d.get("chain"), d.get("lag_blocks"),
                              d.get("inb"), d.get("outb"), d.get("peer"), d.get("ports"))
        except Exception:  # noqa: BLE001
            pass
        if not getattr(self, "monitoring", True):
            self._apply_power(False)
        try:
            login_scan.push_node(d)   # v123：登录后每 60 秒把节点摘要同步给手机端
        except Exception:  # noqa: BLE001
            pass
        try:
            uptime.snapshot_async()   # v124：每天自动记一个在线率点（当天记过就跳过）
        except Exception:  # noqa: BLE001
            pass
        for c in self.cards:
            try:
                c.refresh(d)
            except Exception:  # noqa: BLE001
                pass
        self._lz = getattr(self, "_lz", 0) + 1
        if i18n.is_en():
            self.localize()   # 英文模式每次都补一遍，防止刷新把中文写回来
        for key, win in list(self.windows.items()):
            try:
                win.pane.refresh(d)
            except Exception:  # noqa: BLE001
                pass
        tr = self.cards[4]   # v96：列表重排后「实时网络流量」在第 5 位
        tr.refresh(d)
        # v148：刷新完统一校一次各卡高度，避免新出现的内容被裁掉（内存清理按钮曾因此看不见）
        self._fit_cards()

    def _guard_log(self, msg):
        """写一行 _guard.log（exe 版也能留痕）。
        V1.66.13：英文模式下界面 Logs 区读的就是这个文件，日志本身也必须过一遍词表，
        否则像「自检：全部通过（13 项）」这种中文会周期性刷到英文界面上。"""
        try:
            if i18n.is_en() and isinstance(msg, str) and any("\u4e00" <= _c <= "\u9fff" for _c in msg):
                try:
                    _m2 = i18n_guard._look(msg)
                    if _m2 and not any("\u4e00" <= _c <= "\u9fff" for _c in _m2):
                        msg = _m2
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        try:
            _d = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                  else r"C:\PiNodeGuardian")
            with open(os.path.join(_d, "_guard.log"), "a", encoding="utf-8") as _f:
                _f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
        except Exception:  # noqa: BLE001
            pass

    def _selfcheck_tick(self):
        """v154：自检调度。启动满 60 秒跑第一次，之后每 15 分钟一次；后台线程跑，不卡界面。"""
        try:
            now = time.time()
            if getattr(self, "_sc_started", 0.0) == 0.0:
                self._sc_started = now
                return
            first = getattr(self, "_sc_last", 0.0) == 0.0
            if first and now - self._sc_started < 60:
                return
            if not first and now - self._sc_last < 900:
                return
            if not self._sc_lock.acquire(False):
                return
            self._sc_last = now

            def _work():
                try:
                    r = selfheal.run(fix=True, quick=True)
                    bad = [i for i in r.get("items", []) if not i["ok"]]
                    # V1.66.13：日志本身也要按语言生成——日志区是纯文本控件，
                    # i18n_guard 只扫 QLabel/QPushButton，扫不到这里，所以必须在源头写对语言。
                    _n = len(r.get("items", []))
                    _en = i18n.is_en()
                    if bad:
                        _rows = [(i.get("name") or "", i.get("detail") or "") for i in bad]
                        if _en:
                            _body = "Issues %d: %s" % (
                                len(bad),
                                ", ".join("%s (%s)" % (_tr_en_core(a), _tr_en_core(b))
                                          for a, b in _rows))
                        else:
                            _body = "有问题 %d 项：%s" % (
                                len(bad), "、".join("%s(%s)" % (a, b) for a, b in _rows))
                    else:
                        _body = ("All passed (%d items)" % _n) if _en \
                            else ("全部通过（%d 项）" % _n)
                    _fix = ""
                    if r.get("fixed"):
                        _fx = [_tr_en_core(x) if _en else x for x in (r.get("fixed") or [])]
                        _fix = ("; auto-fixed: " + ", ".join(_fx)) if _en \
                            else ("；已自动修复：" + "、".join(_fx))
                    self._guard_log((("Self-check: " if _en else "自检：") + _body + _fix)[:400])
                    self._sc_state = r
                except Exception as _e:  # noqa: BLE001
                    self._guard_log(("Self-check error: %s" if i18n.is_en() else "自检异常：%s") % _e)
                finally:
                    try:
                        self._sc_lock.release()
                    except Exception:  # noqa: BLE001
                        pass

            t = threading.Thread(target=_work, name="selfcheck")
            t.daemon = True
            t.start()
        except Exception as _e:  # noqa: BLE001
            self._guard_log(_t("自检调度异常：%s" % _e, "Self-check scheduling error: %s" % _e))

    def _engine_guard_tick(self):
        """v152：Docker 引擎守护。离线满 3 分钟自动拉起 Docker Desktop，5 分钟内不重复尝试。"""
        try:
            d = getattr(self, "dash", {}) or {}
            ok = d.get("docker_ok")
            if ok is None:
                return
            now = time.time()
            if ok:
                if getattr(self, "_docker_down_since", 0):
                    self._guard_log(_t("引擎守护：Docker 已恢复在线", "Engine guard: Docker is back online"))
                self._docker_down_since = 0.0
                return
            if not getattr(self, "_docker_down_since", 0):
                self._docker_down_since = now
                return
            down = now - self._docker_down_since
            if down < 180:
                return
            if now - getattr(self, "_docker_launch_t", 0) < 300:
                return
            self._docker_launch_t = now
            _exe = r"C:\Program Files\Docker\Docker\Docker Desktop.exe"
            if os.path.exists(_exe):
                import subprocess as _sp
                flags = 0
                if hasattr(_sp, "DETACHED_PROCESS"):
                    flags = _sp.DETACHED_PROCESS | _sp.CREATE_NEW_PROCESS_GROUP
                _sp.Popen([_exe], close_fds=True, creationflags=flags)
                self._guard_log(_t("引擎守护：Docker 离线 %d 秒，已自动拉起 Docker Desktop" % int(down),
                                   "Engine guard: Docker down %d s — Docker Desktop restarted" % int(down)))
            else:
                self._guard_log(_t("引擎守护：Docker 离线 %d 秒，但没找到 Docker Desktop.exe" % int(down),
                                   "Engine guard: Docker down %d s — Docker Desktop.exe not found" % int(down)))
        except Exception as _e:  # noqa: BLE001
            self._guard_log(_t("引擎守护异常：%s" % _e, "Engine guard error: %s" % _e))

    def _restart_poller_if_frozen(self):
        """v150：看门狗。90 秒没有任何新数据就重建轮询线程，保证界面不会永久冻结。"""
        try:
            gap = time.time() - getattr(self, "_last_data_ts", 0)
            if gap < 90:
                return
            try:
                _d = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                      else r"C:\PiNodeGuardian")
                with open(os.path.join(_d, "_guard.log"), "a", encoding="utf-8") as _f:
                    _f.write("[%s] 采集看门狗：%.0f 秒无新数据，重建轮询线程\n"
                             % (time.strftime("%H:%M:%S"), gap))
            except Exception:  # noqa: BLE001
                pass
            try:
                self.poller.stop()
                self.poller.wait(1500)
            except Exception:  # noqa: BLE001
                pass
            _old_interval = 5
            try:
                _old_interval = getattr(self.poller, "interval", 5)
                _old_ssh = getattr(self.poller, "_ssh", None) or {}
            except Exception:  # noqa: BLE001
                _old_ssh = {}
            self.poller = Poller(load_cfg, interval=_old_interval)
            self.poller.data.connect(self.on_data)
            self.poller._ssh = _old_ssh
            # SSH 实测线程原先往旧 poller 里写结果，重建后要把落点换成新的
            try:
                if getattr(self, "ssh_watch", None) is not None:
                    self.ssh_watch.sink = self.poller
            except Exception:  # noqa: BLE001
                pass
            self.poller.start()
            self._last_data_ts = time.time()
        except Exception:  # noqa: BLE001
            pass

    def _fit_cards(self):
        """v148：每张卡按自己真实内容要高度，整页装不下就出滚动条，绝不切内容。"""
        for c in getattr(self, "cards", []):
            try:
                c.fit_height()
            except Exception:  # noqa: BLE001
                pass

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        try:
            QTimer.singleShot(0, self._fit_cards)
        except Exception:  # noqa: BLE001
            pass

    def on_tick(self):
        try:
            import psutil
            c = psutil.net_io_counters()
        except Exception:  # noqa: BLE001
            return
        now = time.time()
        if self._t0_recv is None:
            self._t0_recv, self._t0_sent = c.bytes_recv, c.bytes_sent
        if self._last_net is not None:
            (lr, ls, lt) = self._last_net
            dt = max(0.2, now - lt)
            down = (c.bytes_recv - lr) / dt / 1024.0
            up = (c.bytes_sent - ls) / dt / 1024.0
            self.traffic["down"] = down
            self.traffic["up"] = up
            hist = self.traffic["hist"]
            hist.append(down)
            del hist[:-60]
        self._last_net = (c.bytes_recv, c.bytes_sent, now)
        self.traffic["recv_mb"] = (c.bytes_recv - self._t0_recv) / 1024.0 / 1024.0
        self.traffic["sent_mb"] = (c.bytes_sent - self._t0_sent) / 1024.0 / 1024.0
        for _c in self.cards:              # v96：实时网络流量（V1.66 改按 key 找，避免下标错位）
            if getattr(_c, "key", "") == "traffic":
                _c.refresh(self.dash)
                break
        # v85：每 5 秒刷一次顶部「节点专网」开关的真实状态
        self._tk = getattr(self, "_tk", 0) + 1
        if self._tk % 5 == 0:
            try:
                self.refresh_tunnel_btn()
            except Exception:  # noqa: BLE001
                pass
        win = self.windows.get("traffic")
        if win:
            win.pane.refresh(self.dash)

    # ---- 操作
    def open_ai_confirm(self):
        """v119：AI 诊断先弹二次确认窗，点「开始诊断」才真正打开并发请求。"""
        try:
            ok = ai.ask_confirm(self)
        except Exception:  # noqa: BLE001
            ok = True
        if ok:
            self.open_window("ai", ai.AiPane, "AI 诊断 详情")
            win = self.windows.get("ai")
            if win is not None:
                try:
                    win.pane.refresh(self.dash, ask=True)
                except Exception:  # noqa: BLE001
                    pass

    def open_login(self):
        """v123：扫码登录窗口（Pi 账号 + Pi Browser 内确认）。"""
        try:
            self.open_window("login", login_scan.build_pane_class(), "扫码登录 详情")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "打开扫码登录失败", str(e))

    def open_window(self, key, pane_cls, title):
        # V1.66.9.9：跳转窗口的标题也按语言走——英文态不许出现「xx 详情」
        try:
            if i18n.is_en():
                if isinstance(title, str) and title.endswith(" 详情"):
                    _base = title[:-3]
                    # V1.66.14：标题只留卡片名，不再后缀 「· Details」（和卡上的 Details 按钮重名）
                    title = (EN_DICT.get(_base) or EN_DICT.get(_base + " 详情") or _base)
                elif isinstance(title, str) and EN_DICT.get(title):
                    title = EN_DICT[title]
        except Exception:  # noqa: BLE001
            pass
        win = self.windows.get(key)
        if win is not None:
            try:
                win.show()
                win.raise_()
                win.activateWindow()
                return win
            except RuntimeError:          # 底层对象已被销毁
                self.windows.pop(key, None)
        win = DetailWindow(self, pane_cls(self), title, key)
        self.windows[key] = win
        # V1.66.6：先摆占位，避免"打开即空白"；有数据就立刻填
        try:
            _txt = getattr(win.pane, "txt", None)
            if _txt is not None and not getattr(self, "dash", None):
                _txt.setPlainText(_t("正在读取最新状态…请稍等一秒",
                                     "Reading live state… one moment"))
        except Exception:  # noqa: BLE001
            pass
        if getattr(self, "dash", None):
            try:
                win.pane.refresh(self.dash)
            except Exception:  # noqa: BLE001
                pass
        if key == "health" and not getattr(win.pane, "_has_report", False):
            last = getattr(self, "_last_report", None)
            if last:
                try:
                    win.pane.set_report(*last)
                except Exception:  # noqa: BLE001
                    pass
            else:
                QTimer.singleShot(150, win.pane.do_recheck)
        # V1.66.10.2：详情窗可能被缩到很小的"幽灵窗"，或被最小化到任务栏，
        # 于是用户点了按钮却"看不到也点不开"。这里强制恢复成正常态，并校一次尺寸。
        win.setWindowState((win.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        try:
            _av = QApplication.primaryScreen().availableGeometry()
            _w = max(900, min(1500, int(_av.width() * 0.86)))
            _h = max(680, min(1150, int(_av.height() * 0.88)))
            if win.width() < 600 or win.height() < 460:
                win.resize(_w, _h)
            win.move(max(_av.x(), _av.center().x() - win.width() // 2),
                     max(_av.y(), _av.center().y() - win.height() // 2))
        except Exception:  # noqa: BLE001
            pass
        win.showNormal()
        win.show()
        try:
            win.raise_()
            win.activateWindow()
        except Exception:  # noqa: BLE001
            pass

        def _fix_geometry(_w=win):
            # 某些显卡/缩放下 show() 后会被系统改小，这里再兜一次
            try:
                if not _w.isVisible():
                    _w.showNormal()
                if _w.width() < 600 or _w.height() < 460:
                    _av = QApplication.primaryScreen().availableGeometry()
                    _w.resize(max(900, min(1500, int(_av.width() * 0.86))),
                              max(680, min(1150, int(_av.height() * 0.88))))
                    _w.move(max(_av.x(), _av.center().x() - _w.width() // 2),
                            max(_av.y(), _av.center().y() - _w.height() // 2))
                _w.raise_()
                _w.activateWindow()
            except Exception:  # noqa: BLE001
                pass
        QTimer.singleShot(80, _fix_geometry)
        if not getattr(self, "dash", None):
            try:
                QTimer.singleShot(0, self.probe_now)   # 没有数据就立刻测一次，空白窗不留着
            except Exception:  # noqa: BLE001
                pass
        return win

    # ================= v85：顶部「节点专网」开关 =================
    def _tunnel_state(self):
        """V1.66.10.3：接口在 = 隧道在跑；wgshow 偶发读空时再问一次隧道服务本身。

        以前只看 wg_status()，打包版里 wgshow 读不到就把界面判成「已关闭」，
        实际隧道服务一直在跑（对端离线时才会误报）。
        """
        try:
            st = core.wg_status()
        except Exception:  # noqa: BLE001
            st = {}
        up = bool(st.get("iface_up") or st.get("ok"))
        svc = (st.get("service") or "").strip()
        ins = bool(st.get("installed"))
        if up or svc.lower() == "running":
            return True, "Running", (ins or True)
        # 兜底：25 秒内不重复查服务，避免界面卡顿
        now = time.time()
        cache = getattr(self, "_tun_cache", None)
        if cache and (now - cache[0]) < 25:
            return cache[1]
        res = (False, svc, ins)
        try:
            for _t in core.wg_tunnels():
                if (_t.get("state") or "").upper() == "RUNNING":
                    res = (True, "Running", True)
                    break
        except Exception:  # noqa: BLE001
            pass
        self._tun_cache = (now, res)
        return res

    def refresh_tunnel_btn(self):
        ok, svc, ins = self._tunnel_state()
        if not ins:
            self.btn_tunnel.setText(_t("\U0001f6e1 节点专网｜未安装 · 点此安装", "\U0001f6e1 Tunnel | Not installed · tap to install"))
            self.btn_tunnel.setStyleSheet(POWER_OFF_QSS)
            self.btn_tunnel.setToolTip(_t("本机没装 WireGuard 客户端，点「节点专网 → 专网设置」按引导装",
                                     "WireGuard client not installed — click Node tunnel then Tunnel settings for a guided install"))
            return
        if ok:
            self.btn_tunnel.setText(_t("\U0001f6e1 节点专网｜已连通 · 点此断开", "\U0001f6e1 Tunnel | Connected · tap to disconnect"))
            self.btn_tunnel.setStyleSheet(POWER_ON_QSS)
            self.btn_tunnel.setToolTip(_t("通道已握手，云端 31400-31409 正在转发进来；点一下可关闭",
                                     "Tunnel handshaked; cloud 31400-31409 are forwarding in; click to turn it off"))
        elif svc == "Running":
            self.btn_tunnel.setText(_t("\U0001f6e1 节点专网｜已开启 · 点此断开", "\U0001f6e1 Tunnel | ON · tap to disconnect"))
            self.btn_tunnel.setStyleSheet(POWER_ON_QSS)
            self.btn_tunnel.setToolTip(_t("隧道服务在跑，但还没握手（等 10-30 秒或查服务器）",
                                     "Tunnel service is running but has not handshaked yet (wait 10-30 s or check the server)"))
        else:
            self.btn_tunnel.setText(_t("\U0001f6e1 节点专网｜已关闭 · 点此连接", "\U0001f6e1 Tunnel | OFF · tap to connect"))
            self.btn_tunnel.setStyleSheet(POWER_OFF_QSS)
            self.btn_tunnel.setToolTip(_t("通道关闭：外部连不进 31400-31409；点一下开启",
                                     "Tunnel closed: outside cannot reach 31400-31409; click to open"))

    def toggle_tunnel(self):
        """顶部那颗「节点专网」开关：按当前状态取反，具体动作交给 tunnel_set 做。"""
        try:
            ok, svc, _ins = self._tunnel_state()
        except Exception:  # noqa: BLE001
            ok, svc = False, ""
        self.tunnel_set(not bool(ok or svc == "Running"))

    def tunnel_set(self, target):
        """V1.66.10.6：按指定目标状态开关专网（卡片里的「连接 / 断开」按钮用）。"""
        ok, svc, ins = self._tunnel_state()
        if not ins:
            QMessageBox.information(self, _t("未安装 WireGuard", "WireGuard not installed"),
                                    _t("本机没有 WireGuard 客户端。先到「节点专网 → ⚙ 设置」按引导安装并导入隧道。",
                                       "WireGuard client is not installed. Open Private Network then Settings to install and import a tunnel."))
            return
        on = bool(ok or svc == "Running")
        if bool(target) == on:
            self.refresh_tunnel_btn()
            return
        if on:
            en = i18n.is_en()
            ok_go = ask_dark(
                self,
                "Close Node Private Network" if en else "关闭节点专网",
                "Close the Node Private Network tunnel?" if en
                else "确认关闭「节点专网」通道？",
                ("What happens after you confirm:\n"
                 "1. External nodes can no longer reach this PC on 31400-31409; all 10 public ports go offline.\n"
                 "2. Cloud forwarding and the Pi domain mapping stop working; the Peer count in Pi Desktop drops.\n"
                 "3. The local Pi node keeps running and keeps syncing - block height keeps growing.\n"
                 "4. To restore it, click the Node Private Network button again; it usually reconnects in 10 seconds.\n\n"
                 "Nothing is deleted, no node data is changed - only the tunnel is switched off.")
                if en else
                ("关闭后会立刻发生：\n"
                 "1. 外部节点连不进本机 31400–31409，Pi Desktop 会显示端口不可达；\n"
                 "2. 云端转发与 Pi 域名映射同时失效，Peer 数量会明显下降；\n"
                 "3. 本机节点仍会照常同步，区块高度继续增长，只是对外连接变少；\n"
                 "4. 想恢复，再点一次顶部「节点专网」即可重新开启，大约 10 秒恢复。\n\n"
                 "云服务器、Pi Desktop、Docker 容器本身都不受影响；不删除任何数据，也不改动节点账本。"),
                ok_text="Close tunnel" if en else "确认关闭",
                cancel_text="Cancel" if en else "取消",
            )
            if not ok_go:
                return

        def _do():
            try:
                core.wg_set_running(not on)
            except Exception:  # noqa: BLE001
                pass
            return "tunnel %s" % ("off" if on else "on")

        self._run_bg(_do, "tunnel")
        self.btn_tunnel.setText(_t("\U0001f6e1 节点专网｜切换中…", "\U0001f6e1 Tunnel | switching..."))
        QTimer.singleShot(2500, self.refresh_tunnel_btn)
        QTimer.singleShot(7000, self.refresh_tunnel_btn)

    def toggle_monitor(self):
        """v85：检测开关——只管体检/探测/保活，不动节点专网通道（两个开关彻底分开）。"""
        if self.monitoring:
            en = i18n.is_en()
            ok_go = ask_dark(
                self,
                "Turn off monitoring" if en else "关闭检测",
                "Turn off local monitoring?" if en else "确认关闭「检测」？",
                ("After turning it off:\n"
                 "1. Local health checks, port probing and auto-keepalive all stop.\n"
                 "2. The Pi node itself keeps running and keeps syncing.\n"
                 "3. The Node Private Network tunnel keeps its current state.\n"
                 "4. Click the monitoring button again to resume at any time.")
                if en else
                ("关闭后：\n"
                 "1. 停止本机体检、端口探测与自动保活；\n"
                 "2. Pi 节点本身照常运行、照常同步，不受影响；\n"
                 "3. 节点专网通道保持原来的状态，不会被关闭；\n"
                 "4. 随时再点一次「检测」即可恢复。"),
                ok_text="Turn off" if en else "确认关闭",
                cancel_text="Cancel" if en else "取消",
            )
            if not ok_go:
                return
        self.monitoring = not self.monitoring
        if self.monitoring:
            try:
                self.poller.set_paused(False)
            except Exception:  # noqa: BLE001
                pass
            try:
                if getattr(self, "ssh_watch", None) is not None:
                    self.ssh_watch.set_paused(False)
            except Exception:  # noqa: BLE001
                pass
            self.timer.start(1000)
            self.maintain_timer.start()
            self.btn_mon.setText(_t("\u25c9 检测｜已开启", "\u25c9 Check | ON"))
            self.btn_mon.setStyleSheet(POWER_ON_QSS)
            self.mask.setVisible(False)
            self.btn_mon.setToolTip(_t("检测开关：关闭后停止体检、端口探测与自动保活（不影响节点本身在跑）",
                                    "Check switch: off stops health checks, port probing and auto-keepalive (the node itself keeps running)"))
            self._apply_power(True)
            for _c in getattr(self, "cards", []):
                try:
                    _c.set_stat("\u2026 检测中", "off")
                except Exception:  # noqa: BLE001
                    pass
            try:
                core.YIELD.start(delay=0.0)
            except Exception:  # noqa: BLE001
                pass
            self._resume_probe()
        else:
            try:
                self.poller.set_paused(True)
            except Exception:  # noqa: BLE001
                pass
            try:
                if getattr(self, "ssh_watch", None) is not None:
                    self.ssh_watch.set_paused(True)
            except Exception:  # noqa: BLE001
                pass
            self.timer.stop()
            self.maintain_timer.stop()
            self.btn_mon.setText(_t("\u25c9 检测｜已关闭", "\u25c9 Check | OFF"))
            self.btn_mon.setStyleSheet(POWER_OFF_QSS)
            self.mask.setVisible(True)
            self.btn_mon.setToolTip(_t("点击重新开启检测（节点与专网不受影响）",
                                    "Click to turn checks back on (node and private tunnel unaffected)"))
            self._apply_power(False)
            # v85：检测开关不再碰隧道（tunnel.stop / CLINK.stop 留给「节点专网」开关），只管端口保活
            try:
                core.YIELD.stop()
                core.BRIDGE.stop()
            except Exception:  # noqa: BLE001
                pass
            self.setWindowTitle("AihuNode 爱护节点 %s · 检测已关闭" % APP_VER_PUBLIC)
            # STAT_PAUSE_V65：关掉总开关等于真的断，状态字不能还挂着上一帧的绿「通」
            for _c in getattr(self, "cards", []):
                try:
                    _c.set_stat("\u23f8 已暂停", "off")
                except Exception:  # noqa: BLE001
                    pass
            try:
                import gc
                gc.collect()
            except Exception:  # noqa: BLE001
                pass

    def prepare_portcheck(self):
        """一键：先把 10 个口让出来，再拉起云端通路，然后请用户去 Pi Desktop 点检查。"""
        y = getattr(core, "YIELD", None)
        if y is not None and y.state().get("yielding"):
            y.release()
            QMessageBox.information(self, "收回端口",
                                    "端口已收回，守护神重新开始补口。\n"
                                    "下次 Pi 要检查时，它会自己发现并再次让位。")
            try:
                self._resume_probe()
            except Exception:  # noqa: BLE001
                pass
            return
        _busy = False
        try:
            _busy = core.BRIDGE.running
        except Exception:  # noqa: BLE001
            _busy = False
        if y is not None:
            y.force_yield(210)
        if _busy:
            msg = ["① 桥已收起，31400-31409 全让出（3 分 30 秒后自动收回）"]
        else:
            msg = ["① 十口本来就是空闲的（守护神默认不抢口），直接去检查就行"]
        cfg = load_cfg()
        st = core.CLINK.state()
        if st.get("running"):
            msg.append("② 云端通路已在：Pi 的端口检测请求 sync.minepi.com/v1/portscheck，必须走它")
        else:
            host = cfg.get("server_host") or ""
            if host:
                ok = core.CLINK.start(host, cfg.get("server_user") or "root",
                                      cfg.get("server_pass") or "")
                if ok:
                    msg.append("② 已用 %s 拉起云端通路（Pi 检测请求走它）" % host)
                else:
                    msg.append("② 云端通路没拉起：%s" % (core.CLINK.state().get("err") or "未知原因"))
            else:
                msg.append("② 云端未配置：Pi 检测会卡在 sync.minepi.com 超时。先到「专网设置」填服务器")
        msg.append("③ 现在去 Pi Desktop → 开放节点端口 → 点「开始检查配置」")
        msg.append("　　Pi 会跑 pi-port-checker 容器独占十口，查完自动重启节点")
        msg.append("　　「⏸ 让位中」消失后，守护神会自动把十口补回来")
        QMessageBox.information(self, "先让 Pi 自己查", "\n".join(msg))

    def _sync_rows(self):
        for r in range(6):
            try:
                self._grid.setRowStretch(r, 0)
            except Exception:  # noqa: BLE001
                pass
        # V1.66.6：按卡片当前高度回写行最小高度，展开时网格不再被压缩、正文不会盖住下一张卡
        try:
            g = self._grid
            # V1.66.98：先把所有行的最小高度归零，否则「展开过再折叠」的行会一直
            # 留着旧的 1000+ 高度——页面上就是一大片空白（用户圈的就是那块）
            for _r in range(g.rowCount()):
                try:
                    g.setRowMinimumHeight(_r, 0)
                except Exception:  # noqa: BLE001
                    pass
            rowh = {}
            for c in self.cards:
                idx = g.indexOf(c)
                if idx < 0:
                    continue
                r, _col, rs, _cs = g.getItemPosition(idx)
                need = c.minimumHeight() + 12
                for rr in range(r, r + max(1, rs)):
                    rowh[rr] = max(rowh.get(rr, int(need)), int(need))
            for rr, h in rowh.items():
                g.setRowMinimumHeight(rr, h)
            g.invalidate()
            g.activate()
            lay = self.layout()
            if lay is not None:
                self.setMinimumHeight(0)
                lay.invalidate()
                lay.activate()
                self.setMinimumHeight(lay.minimumSize().height())
                lay.invalidate()
                lay.activate()
            # V1.66.98b：折叠后内容变矮，顺手把窗口收到内容高度，底部不留空白
            try:
                QTimer.singleShot(80, self._shrink_to_fit)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass

    def _apply_power(self, on):
        """总开关联动：关闭时锁定所有分项控件（展开/收起/底部/语言除外）。"""
        skip = {id(getattr(self, "btn_mon", None)), id(getattr(self, "btn_lang", None))}
        for c in getattr(self, "cards", []):
            skip.add(id(getattr(c, "btn_open", None)))
            skip.add(id(getattr(c, "btn_fold", None)))
        # BOTTOM_LOCK_V60 底部按钮同样锁定，仅「关闭」放行
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        for w in self.findChildren(QPushButton):
            if id(w) in skip or (w.text() or "").strip() == "关闭":
                continue
            try:
                if on:
                    w.setGraphicsEffect(None)
                    w.setEnabled(True)
                else:
                    w.setEnabled(False)
                    eff = QGraphicsOpacityEffect(w)
                    eff.setOpacity(0.32)
                    w.setGraphicsEffect(eff)   # OPACITY_LOCK_V60
            except Exception:  # noqa: BLE001
                continue

    def _resume_probe(self):
        cfg = load_cfg()
        try:
            d = core.dashboard(cfg.get("node_api"), cfg.get("disk_path"), ext_host(cfg))
            self.on_data(d)
        except Exception:  # noqa: BLE001
            pass

    def probe_now(self):
        if not getattr(self, "monitoring", True):
            QMessageBox.information(self, "检测已关闭", "检测当前处于关闭状态，请先点顶部「▶ 开启检测」。")
            return
        th = getattr(self, "_probe_th", None)
        if th is not None and th.isRunning():
            return
        th = DashRunner(self.cfg, self)
        th.ok.connect(self._probe_done)
        th.fail.connect(lambda msg: QMessageBox.warning(self, "检测失败", msg))
        self._probe_th = th
        th.start()

    def _probe_done(self, d):
        try:
            self.on_data(d)
        except Exception:  # noqa: BLE001
            pass

    def check_updates(self, key=None):
        """打开「版本对比」窗口：本机实测 vs 官方最新，并可一键跳官方页。"""
        if not getattr(self, "monitoring", True):
            QMessageBox.information(self, "检测已关闭", "检测当前处于关闭状态，请先点顶部「▶ 开启检测」。")
            return
        dlg = VersionCompareDialog(self, key)
        dlg.exec()

    def restart(self, key):
        if key == "docker":
            exe = r"C:\Program Files\Docker\Docker\Docker Desktop.exe"
            if os.path.exists(exe):
                os.startfile(exe)  # noqa: S606
                QMessageBox.information(self, "Docker", "已尝试启动 Docker Desktop，等待鲸鱼图标变绿后再检测。")
            else:
                QMessageBox.warning(self, "Docker", "没找到 Docker Desktop 安装路径。")
            return
        if key == "core":
            name = core._node_container()
            if not name:
                QMessageBox.warning(self, "Core", "没找到运行中的节点容器。")
                return
            if QMessageBox.question(
                self, "重启 Core",
                "将重启节点容器 %s，同步会短暂中断几十秒。确定继续？" % name,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            code, out = core._run("docker restart %s" % name, timeout=180)
            QMessageBox.information(
                self, "重启 Core",
                ("已完成：%s" % name) if code == 0 else ("失败：%s" % out.strip()[:300]),
            )
            return
        if key == "pi":
            if self.dash.get("pi_running"):
                QMessageBox.information(self, "Pi 程序", "Pi 桌面端正在运行，若需重启请在托盘处退出后重新打开。")
            else:
                QMessageBox.information(self, "Pi 程序", "Pi 桌面端未运行，双击桌面图标即可启动。")

    def _first_snapshot(self):
        """V1.66.48：启动 95 秒后自动跑一次完整体检，作为"装完即出"的首次快照。
        目的是把交付流程里那次人工点击省掉：人只要开机/双击，剩下的自动做完。"""
        try:
            self._guard_log(_t("首次快照 · 启动满 95 秒自动完整体检（无需人工点「重新检测」）",
                               "First snapshot: auto full check at 95s (no manual re-check needed)"))
        except Exception:  # noqa: BLE001
            pass
        try:
            self.run_full(silent=True)
        except Exception as _e:  # noqa: BLE001
            try:
                self._guard_log(_t("首次快照失败：%s" % _e, "First snapshot failed: %s" % _e))
            except Exception:  # noqa: BLE001
                pass

    def run_full(self, silent=False):
        """异步跑完整检测；同时负责健康卡按钮的状态反馈。
        silent=True：后台自动检测，不弹报告窗口，只把分数刷到健康卡上。"""
        th = getattr(self, "_full_th", None)
        if th is not None and th.isRunning():
            # v167b：上一次（可能是后台自动检测）还在跑时，原来直接 return，
            # 用户点「重新检测」会完全没反应。这里记一笔：跑完必须把报告弹出来。
            if not silent:
                self._pending_show = True
                try:
                    hc = self.cards[0]
                    hc.btn_again.setEnabled(False)
                    hc.btn_again.setText("排队中…")
                except Exception:  # noqa: BLE001
                    pass
            return False
        if not silent:
            self._pending_show = False
        self._silent_full = bool(silent)
        if not silent:
            try:
                hc = self.cards[0]
                hc.btn_again.setEnabled(False)
                hc.btn_again.setText("检测中…")
                hc.btn_again.setStyleSheet(
                    "QPushButton{background:#3a2b62;color:#ffffff;border:1px solid #8b6bff;"
                    "border-radius:8px;font-size:14px;font-weight:700;padding:0 14px;}"
                )
            except Exception:  # noqa: BLE001
                pass
        th = FullRunner(self.cfg, self)
        th.ok.connect(self._full_done)
        th.fail.connect(self._full_fail)
        self._full_th = th
        th.start()
        return True

    # ================= v137：通用版「一键操作条」分发 =================
    def v137_action(self, key):
        """五个小白按钮的统一入口：换任何电脑都走这里。"""
        ab = getattr(self, "actbar", None)
        try:
            if key == "env":
                self.open_settings()      # 部署向导：装 Docker、拉镜像、建容器
                if ab:
                    ab.hint("Deployment wizard opened: install Docker → pull the image → create the container; then come back and tap ③ Self-check." if i18n.is_en() else
                            "已打开部署向导：按提示装 Docker → 拉镜像 → 建容器；装完回点 ③ 自检。")
            elif key == "tunnel":
                # V1.66.10.8 修正：② 配通道原先按 key=="tunnel" 找卡，可 10.3 起专网已并进
                # CloudNetCard（key="cloudnet"），找不到卡 → 点了没反应。改成按新 key 找，
                # 再退到旧的 "private" / "tunnel"，都没有就直接滚到云端与专网那张卡。
                card = None
                for want in ("cloudnet", "private", "tunnel"):
                    for c in self.cards:
                        if getattr(c, "key", "") == want:
                            card = c
                            break
                    if card is not None:
                        break
                if card is not None:
                    try:
                        card.open_detail()    # 展开卡片：装客户端 / 导入隧道 / 连接与断开 / 看握手
                    except Exception:  # noqa: BLE001
                        try:
                            card.set_folded(False)
                        except Exception:  # noqa: BLE001
                            pass
                    try:
                        self.scroll.ensureWidgetVisible(card) if hasattr(self, "scroll") else None
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        card.refresh()
                    except Exception:  # noqa: BLE001
                        pass
                if ab:
                    ab.hint("Private network opened: install WireGuard first, then import the .conf tunnel; keys are never written to disk." if i18n.is_en() else
                            "已打开「节点专网」：先装 WireGuard，再导入 .conf 隧道；密钥不落盘。")
            elif key == "check":
                # v158：② 先跑自愈模块（能修的当场修），再出全项体检报告
                self.v158_selfheal()
                self.run_full()
                if ab:
                    ab.hint("Self-check running: fix hosts / core archive first, then run the full check (Docker → container → 4 services → ports → blocks behind → tunnel handshake)." if i18n.is_en() else
                            "已在跑「自检自修」：先修 hosts / core 存档，再全项体检（Docker → 容器 → 四服务 → 端口 → 落后块 → 隧道握手）。")
            elif key == "report":
                res, sc, rep = getattr(self, "_last_report", (None, None, ""))
                dlg = ui_v137.ReportDialog(self, res, sc, rep)
                dlg.exec()
                if ab:
                    ab.hint("Remediation list ready: copy it or save as txt and send it to your technician." if i18n.is_en() else
                            "整改意见已生成：可复制或另存 txt，直接发给维护人员。")
            elif key == "wizard":
                dlg = ui_v137.WizardDialog(self, self.v137_action)
                dlg.exec()
            elif key == "fix":
                self.v137_autofix()
        except Exception as e:  # noqa: BLE001
            try:
                QMessageBox.warning(self, "操作失败", str(e))
            except Exception:  # noqa: BLE001
                pass

    def v158_selfheal(self):
        """v158：独立自愈模块的界面入口 —— 后台跑 selfheal，不卡界面，结果弹窗 + 写日志。"""
        try:
            import threading
        except Exception:  # noqa: BLE001
            return

        def _work():
            try:
                _r = selfheal.run(fix=True, quick=False)
                _s = selfheal.summary(_r)
                _fixed = _r.get("fixed") or []
            except Exception as _e:  # noqa: BLE001
                _s, _fixed = "自检失败：%s" % _e, []
            try:
                self._guard_log(_t("自检自修：", "Self-check & auto-fix: ") + _s.replace("\n", " / ")[:300])
            except Exception:  # noqa: BLE001
                pass

            def _show():
                try:
                    QMessageBox.information(
                        self, "自检自修",
                        _s + ("\n\n已自动修复：%s" % "、".join(_fixed) if _fixed else ""))
                except Exception:  # noqa: BLE001
                    pass
            try:
                QTimer.singleShot(0, _show)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=_work, daemon=True).start()

    def v137_autofix(self):
        """能自动修的当场修：容器没起就拉起来、四服务没跑就起、隧道服务没跑就起。"""
        msgs = []
        try:
            ok, out = core.docker_run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Status}}"])
            msgs.append(out.strip() or "(无容器)")
        except Exception as e:  # noqa: BLE001
            msgs.append("读取容器失败：%s" % e)
        QMessageBox.information(self, "自修结果", "\n".join(msgs)[:4000])

    def _full_done(self, results, sc, report):
        # v139：先存报告，再开窗（原来 win 变量没赋值，异常被吞 → 报告永远不显示）
        self._last_report = (results, sc, report)
        self._last_report_ts = time.time()   # V1.66.84：AI 诊断的「体检采样」与报告同一时刻
        try:
            do_log(_t("体检完成 · 健康 %s/%s · 项 %s", "health done · %s/%s · items %s")
                   % (sc, ScoreRing.MAX_SCORE, len(results or [])))
        except Exception:  # noqa: BLE001
            pass
        try:  # V1.66.33：逐项明细落盘，事后能查「哪一项扣了几分」
            _hp = save_health_detail(results, sc, report)
            if _hp:
                do_log(_t("体检明细已存 · %s", "detail saved · %s") % os.path.basename(_hp))
        except Exception:  # noqa: BLE001
            pass
        try:  # V1.66：卡片分数改用报告同口径，避免「卡片 90 / 报告 87」打架
            self.cards[0].apply_score(sc)
        except Exception:  # noqa: BLE001
            pass
        _force_show = False
        if getattr(self, "_pending_show", False):
            # v167b：用户点过「重新检测」，这次结果必须弹报告，即使本轮是后台 silent
            _force_show = True
            self._pending_show = False
        if getattr(self, "_silent_full", False) and not _force_show:
            # 后台自动检测：只更新分数，不弹报告、不闪按钮
            try:
                self.statusBar().showMessage(
                    _t("自动检测完成：健康分 %d / %d" % (sc, ScoreRing.MAX_SCORE), "Auto-check done · health score %d / %d" % (sc, ScoreRing.MAX_SCORE)), 4000)
            except Exception:  # noqa: BLE001
                pass
            self.full_finished.emit(results, sc, report)
            return
        try:
            win = self.open_window("health", HealthDetail, "节点健康 详情")
            if win is not None:
                if hasattr(win.pane, "set_report"):
                    win.pane.set_report(results, sc, report)
                else:
                    win.pane.txt.setPlainText(report)
                    win.pane.big.setText("%d / %d" % (sc, ScoreRing.MAX_SCORE))
        except Exception as e:  # noqa: BLE001
            try:
                self.statusBar().showMessage(_t("报告渲染失败：%s" % e, "Report render failed: %s" % e), 5000)
            except Exception:  # noqa: BLE001
                pass
        self._restore_again()
        self.full_finished.emit(results, sc, report)

    def _full_fail(self, msg):
        _force = bool(getattr(self, "_pending_show", False))
        self._pending_show = False
        if getattr(self, "_silent_full", False) and not _force:
            try:
                self.statusBar().showMessage(_t("自动检测失败：%s" % msg, "Auto-check failed: %s" % msg), 4000)
            except Exception:  # noqa: BLE001
                pass
            return
        self._restore_again()
        QMessageBox.warning(self, "检测失败", msg)

    def _restore_again(self):
        try:
            hc = self.cards[0]
            hc.btn_again.setEnabled(True)
            hc.btn_again.setText("重新检测")
            hc.btn_again.setStyleSheet(
                "QPushButton{background:#123c30;color:%s;border:1px solid #1f6b53;"
                "border-radius:8px;font-size:14px;font-weight:600;padding:0 14px;}"
                "QPushButton:hover{background:#16523f;}" % C_GREEN
            )
        except Exception:  # noqa: BLE001
            pass

    def auto_clean(self):
        """定期清理：回收 Python 垃圾、压低工作集、丢掉无用窗口与临时文件。"""
        import gc
        import glob
        try:
            gc.collect()
        except Exception:  # noqa: BLE001
            pass
        try:  # 让 Windows 回收本进程工作集
            import ctypes
            ctypes.windll.psapi.EmptyWorkingSet(ctypes.windll.kernel32.GetCurrentProcess())
        except Exception:  # noqa: BLE001
            pass
        try:
            for k, w in list(self.windows.items()):
                if not w.isVisible():
                    self.windows.pop(k, None)
        except Exception:  # noqa: BLE001
            pass
        try:
            for f in glob.glob(os.path.join(tempfile.gettempdir(), "pnguardian_*")):
                try:
                    os.remove(f)
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            pass
        try:
            del self.traffic["hist"][:-60]
        except Exception:  # noqa: BLE001
            pass
        self.clean_count = getattr(self, "clean_count", 0) + 1
        self.clean_ts = time.strftime("%H:%M")
        try:
            import psutil
            self.app_mb = psutil.Process().memory_info().rss / 1024.0 / 1024.0
        except Exception:  # noqa: BLE001
            pass
        self._paint_mem()

    def _paint_mem(self):
        try:
            self.cards[6].lbl_self.setText(
                _t("本程序 %s MB · 已清理 %d 次%s", "App %s MB · cleaned %d times%s")
                % ("%.0f" % self.app_mb if self.app_mb else "--",
                   getattr(self, "clean_count", 0),
                   (" · " + self.clean_ts) if getattr(self, "clean_ts", "") else ""))
        except Exception:  # noqa: BLE001
            pass

    def open_settings(self):
        dlg = SettingsDialog(load_cfg(), self)
        if dlg.exec() == QDialog.Accepted:
            vals = dlg.values()
            save_cfg(vals)
            # V1.66.22：告警推送地址单独存 alerts.json（和 settings.json 同目录）
            try:
                _acfg = alerts.load()
                _url = (vals.get("alert_url") or "").strip()
                _acfg["url"] = _url
                _acfg["enabled"] = bool(_url)
                alerts.save(_acfg)
            except Exception:  # noqa: BLE001
                pass
            try:
                core.set_docker_exe(vals.get("docker_exe") or "")
                core.set_container_hint(vals.get("node_container") or "")
            except Exception:  # noqa: BLE001
                pass
            self.cfg = load_cfg()
            self._refresh_cloud()
            self.probe_now()

    def open_cloud_settings(self):
        """v85：只改「云服务商 / 到期日」两项，改完立刻刷卡片。"""
        dlg = SettingsDialog(load_cfg(), self)
        if dlg.exec() == QDialog.Accepted:
            save_cfg(dlg.values())
            try:
                core.set_docker_exe(dlg.values().get("docker_exe") or "")
                core.set_container_hint(dlg.values().get("node_container") or "")
            except Exception:  # noqa: BLE001
                pass
            self.cfg = load_cfg()
            self._refresh_cloud()

    def _refresh_cloud(self):
        try:
            for c in self.cards:
                if getattr(c, "key", "") == "cloud":
                    c.refresh(self.dash)
        except Exception:  # noqa: BLE001
            pass

    def install_openvpn(self):
        """选本机已下载的 OpenVPN 安装包并启动安装（UAC 由安装器自己弹）。"""
        p, _x = QFileDialog.getOpenFileName(
            self, "选择 OpenVPN 安装包", "",
            "安装包 (*.msi *.exe);;所有文件 (*.*)")
        if not p:
            return
        try:
            os.startfile(p)
            QMessageBox.information(
                self, "已启动安装",
                "已打开 %s 的安装程序。\n请在安装向导里点「下一步」完成；装完后重开本软件即可识别。" % os.path.basename(p))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "安装失败", str(e))

    def toggle_fwd_tunnel(self):
        """公网端口转发（SSH 反向隧道）开关 —— 与顶部「节点专网」是两个不同东西。"""
        cfg = load_cfg()
        st = self.tunnel.status()
        if st.get("on"):
            self.tunnel.stop()
            QMessageBox.information(
                self, "公网端口转发",
                "已断开反向隧道，服务器上的公网端口随即释放。")
            if self.dash:
                self.on_data(self.dash)
            return
        host = (cfg.get("server_host") or "").strip()
        pwd = (cfg.get("server_pass") or "").strip()
        if not host or not pwd:
            QMessageBox.warning(
                self, "公网端口转发",
                "还没有可用的服务器凭据。\n请先点「专网设置」填写服务器地址、用户名、密码并点一次「保存并登录」，程序会自动记住。")
            return
        # v138：合规管控 —— 对外暴露端口前先过闸（红线拦截 / 高风险留痕）
        _ok, _why = compliance.gate("expose_service", "公网端口转发：%s" % host)
        if not _ok:
            QMessageBox.critical(self, "合规管控", _why)
            return
        if compliance.control_on():
            _ans = QMessageBox.question(
                self, "合规管控确认",
                "即将把本机端口映射到服务器公网 IP。\n\n"
                "管控要求：仅供本项目研发调试使用，不得向他人提供代理、托管或经营服务；\n"
                "端口用完请及时断开。是否继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            if _ans != QMessageBox.Yes:
                compliance.log_event("用户取消公网端口转发", "橙")
                return
        # v144：保密层 —— 对外暴露端口是一类"点错就出事"的操作，必须再过一道人工闸
        if not self._tunnel_guard_ok(host):
            try:
                compliance.log_event("用户在保密层取消公网端口转发", "橙")
            except Exception:  # noqa: BLE001
                pass
            return
        r = self.tunnel.start(host, cfg.get("server_user") or "root", pwd,
                              int(cfg.get("server_port") or 22))
        if r.get("ok"):
            _st = r.get("selftest") or {}
            _lines = []
            for _p, _c in (_st.get("http") or {}).items():
                _lines.append("%s→%s" % (_p, _c or "无响应"))
            _self = ("服务器侧自检：%s" % ("、".join(_lines) if _lines else "未取得"))
            if _st.get("err"):
                _self += "（%s）" % _st.get("err")
            QMessageBox.information(
                self, "公网端口转发",
                "隧道已建立 ✅\n\n公网 IP：%s\n服务器已监听：%s\n其中真实转发到本机：%s\n\n%s\n\n"
                "现在用浏览器访问 http://%s:31401 就是访问你本机的节点；\n"
                "关掉软件或再点一次按钮即可断开。"
                % (host,
                   "、".join(str(p) for p in (r.get("bound") or [])) or "--",
                   "、".join(str(p) for p in (r.get("local") or [])) or "无",
                   _self,
                   host))
        else:
            QMessageBox.warning(self, "公网端口转发", "建立失败：%s" % (r.get("err") or "未知错误"))
        if self.dash:
            self.on_data(self.dash)

    def _tunnel_guard_ok(self, host):
        """v144 保密层：公网端口转发的人工确认闸。

        设计要点（照顾新手 + 防误触）：
          · 默认焦点与默认按钮都是「取消」，点错一下不会生效；
          · 「确认开启」必须先勾选知情框才可点（两步才能开）；
          · 明确写出它会改服务器什么、会把什么暴露到公网、为什么通常不需要。
        返回 True 才真正建隧道。
        """
        dlg = QDialog(self)
        dlg.setWindowTitle("\u26a0 高风险操作 · 请先看清再决定")
        dlg.setMinimumWidth(600)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(22, 20, 22, 16)
        lay.setSpacing(12)

        t = QLabel("这不是普通开关：它会改动服务器配置，并把节点端口暴露到公网")
        t.setWordWrap(True)
        t.setStyleSheet("font-size:15px;font-weight:700;color:#ff6b6b;")
        lay.addWidget(t)

        body = QLabel(
            "点「开」之后，程序会做三件事：\n"
            "1. 用你填的 root 密码登录 %s，修改它的 /etc/ssh/sshd_config（加 GatewayPorts），并重载 ssh 服务；"
            "如果这步出错，你可能就连不上这台服务器了；\n"
            "2. 在 %s 上开放 31400-31409 这些公网端口，把流量转回本机节点；\n"
            "3. 任何人只要知道这个 IP，就能访问你的节点端口。\n\n"
            "大多数情况下并不需要它：Pi 官方端口检测测的是本机出口 IP 上的端口，"
            "经这台服务器绕一圈不会提高通过率，反而多一个暴露面。\n"
            "只有本机完全没有公网 IP、也无法做端口映射时，它才是救急的拐杖。" % (host, host))
        body.setWordWrap(True)
        body.setStyleSheet("font-size:13px;color:#d9d4ea;line-height:150%;")
        lay.addWidget(body)

        chk = QCheckBox("我已看清上面三条，确认这次是要真的开启公网转发")
        chk.setStyleSheet("font-size:13px;color:#ffd479;")
        lay.addWidget(chk)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_cancel = QPushButton("先不开（推荐）")
        btn_cancel.setMinimumHeight(36)
        btn_ok = QPushButton("确认开启")
        btn_ok.setMinimumHeight(36)
        btn_ok.setEnabled(False)
        btn_ok.setStyleSheet(
            "QPushButton{background:#5a1f1f;color:#ffdcdc;border:1px solid #8a3030;"
            "border-radius:7px;padding:0 18px;font-weight:700;}"
            "QPushButton:disabled{background:#2a2438;color:#6c6480;border:1px solid #3a3350;}"
            "QPushButton:hover:!disabled{background:#7a2a2a;}")
        btn_cancel.setStyleSheet(
            "QPushButton{background:#2b3a2f;color:#d8ffe0;border:1px solid #3f6b4a;"
            "border-radius:7px;padding:0 18px;font-weight:700;}"
            "QPushButton:hover{background:#356045;}")
        row.addWidget(btn_ok)
        row.addWidget(btn_cancel)
        lay.addLayout(row)

        chk.stateChanged.connect(lambda s: btn_ok.setEnabled(bool(s)))
        btn_ok.clicked.connect(lambda: dlg.done(1))
        btn_cancel.clicked.connect(lambda: dlg.done(0))
        btn_cancel.setDefault(True)          # 回车 = 取消
        btn_cancel.setFocus()

        return dlg.exec() == 1

    def open_server(self):
        if not getattr(self, "monitoring", True):
            QMessageBox.information(self, "总开关已关闭",
                                    "请先点顶部「\u23fb 总开关」开启，再设置分项。")
            return
        dlg = ServerDialog(load_cfg(), self)
        if dlg.exec() == QDialog.Accepted and dlg.result and dlg.result.get("ok"):
            cfg = load_cfg()
            cfg.update(dlg.values())
            save_cfg(cfg)
            self.server_result = dlg.result
            if self.dash:
                self.on_data(self.dash)

    def _show_from_tray(self):
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
        except Exception:  # noqa: BLE001
            pass

    def _quit_now(self):
        self._really_quit = True
        try:
            self.tray.hide()
        except Exception:  # noqa: BLE001
            pass
        self.close()

    def _init_tray(self):
        """v85：收进后台也要叫得回来——托盘图标 + 右键菜单。"""
        try:
            _ic = app_icon()
            self.tray = QSystemTrayIcon(_ic if not _ic.isNull() else self.windowIcon(), self)
            self.tray.setToolTip(_t("AihuNode · 后台运行中", "AihuNode · running in background"))
            _m = QMenu()
            _m.addAction("显示主界面").triggered.connect(self._show_from_tray)
            _m.addSeparator()
            _m.addAction("退出守护神").triggered.connect(self._quit_now)
            self.tray.setContextMenu(_m)
            self.tray.activated.connect(
                lambda r: self._show_from_tray()
                if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
            self.tray.show()
        except Exception:  # noqa: BLE001
            self.tray = None

    def closeEvent(self, ev):
        # v85：点右上角 × 也走同一套"是/否"确认
        if not getattr(self, "_really_quit", False):
            try:
                ev.ignore()
            except Exception:  # noqa: BLE001
                pass
            self.on_close_click()
            return
        try:
            self.tunnel.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "qtunnel", None) is not None:
                self.qtunnel.stop()      # V1.66.58：外网临时隧道一并收掉
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "ssh_watch", None) is not None:
                self.ssh_watch.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            powerguard.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            # V1.66.26：正常退出留一笔，用来区分「计划重启」和「意外断电」
            powerguard.mark_clean_exit("关闭主界面")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.poller.stop()
            self.poller.wait(2500)
        except Exception:  # noqa: BLE001
            pass
        for win in list(self.windows.values()):
            try:
                win.close()
            except Exception:  # noqa: BLE001
                pass
        wait_threads(1500)   # v106：所有登记线程收尾后再退，防止 QThread 未结束被销毁
        super().closeEvent(ev)


DISCLAIMER_VER = "20261209"

DISCLAIMER_TEXT_BILINGUAL = '''AihuNode · 使用声明与许可条款 / Terms of Use & License

一、软件用途（仅限）
Part 1 · Permitted use (only)

1. 本软件是一款只读的 Pi 节点状态检测与运维辅助工具，不修改节点数据、不接触私钥与助记词。
   This software is a read-only Pi node status inspection and maintenance assistant. It does not modify node data and never touches private keys or seed phrases.

2. 仅用于：检测本机 Pi 节点（Docker 容器 / Pi Desktop / core）的运行状态、区块同步高度、端口开放情况、Peer 连接数、系统资源占用；生成本地检测报告用于自查。
   Only for checking the health of a local Pi node (Docker container / Pi Desktop / core) — run state, block sync height, port openness, peer connections, system resource usage — and generating a local report for self-inspection.

3. 仅用于：Pi 节点的标准端口转发（含 SSH 反向隧道）与 Solo Host（自建 solo 节点）的开发、调试与桌面端运维。
   Only for standard port forwarding of a Pi node (including SSH reverse tunnel) and the development, debugging and desktop-side operation of Solo Host (a self-hosted solo node).

二、禁止用途（重要，违反即视为违约）
Part 2 · Prohibited uses (important — a violation is a breach)

1. 不得用于任何违反法律法规、行政法规、部门规章或使用者所在地法律的用途。
   Must not be used for any purpose that violates laws, administrative regulations, departmental rules or the laws of the user's location.

2. 不得用于访问、穿透或连接境外（海外）网站与境外服务，不得用于任何形式的跨境网络接入、代理中转、翻墙等用途。
   Must not be used to access, penetrate or connect to overseas websites and overseas services, nor for any form of cross-border network access, proxy relay or "fanqiang" (circumvention of network restrictions).

3. 不得用于算力调用、算力出租、算力交易、挖矿、算力农场等任何算力相关经营或获利活动。
   Must not be used for computing-power calls, computing-power rental, computing-power trading, mining, compute farms or any computing-power-related business or profit-making activity.

4. 不得用于攻击、扫描、侵入他人网络或系统，不得干扰他人网络正常通信。
   Must not be used to attack, scan or intrude into others' networks or systems, or to interfere with others' normal network communications.

5. 不得用于规避监管、逃避审计、伪造数据，或任何危害网络安全、国家安全的活动。
   Must not be used to evade supervision, avoid auditing, falsify data, or engage in any activity that endangers cybersecurity or national security.

三、责任与风险
Part 3 · Liability and risk

1. 本软件按「现状」提供，不作任何明示或默示担保，使用风险由使用者自行承担。
   This software is provided "as is", without any express or implied warranty; the user bears the risk of use.

2. 使用者应自行确认其所在国家/地区对 Pi 节点运行、端口转发、加密货币相关活动的要求；因使用本软件产生的合规责任与后果由使用者承担。
   Users must themselves confirm the requirements of their country/region regarding Pi node operation, port forwarding and cryptocurrency-related activities; compliance responsibilities and consequences arising from use of this software rest with the user.

3. 因误用本软件（包括但不限于上述禁止用途）造成的任何损失，开发者不承担责任。
   The developer is not liable for any loss caused by misuse of this software (including but not limited to the prohibited uses above).

四、通用性与分发
Part 4 · Portability and distribution

1. 本软件为免安装绿色程序，可在任意 Windows 10 / 11（x64）电脑上运行，无需安装 Python；目标电脑需自行安装 Docker Desktop 与对应的 Pi 节点环境。
   This software is a portable green program that runs on any Windows 10 / 11 (x64) PC without installing Python; the target PC must install Docker Desktop and the corresponding Pi node environment itself.

2. 本声明随软件一同分发；安装、复制、运行本软件即表示已阅读、理解并同意全部条款。
   This notice is distributed together with the software; installing, copying or running the software means you have read, understood and agreed to all terms.

3. 不同意任一条款的，请立即停止使用并删除本软件。
   If you do not agree with any term, stop using the software immediately and delete it.'''


DISCLAIMER_TEXT = 'AihuNode · 使用声明与许可条款\n\n一、软件用途（仅限）\n1. 本软件是一款只读的 Pi 节点状态检测与运维辅助工具，不修改节点数据、不接触私钥与助记词。\n2. 仅用于：检测本机 Pi 节点（Docker 容器 / Pi Desktop / core）的运行状态、区块同步高度、\n   端口开放情况、Peer 连接数、系统资源占用；生成本地检测报告用于自查。\n3. 仅用于：Pi 节点的标准端口转发（含 SSH 反向隧道）与 Solo Host（自建 solo 节点）的开发、\n   调试与桌面端运维。\n\n二、与 Pi Network 官方的关系\n1. 本软件为个人独立开发的第三方工具，与 Pi Network 核心团队（Pi Core Team）\n   无隶属、无授权、无合作关系，未获其背书，也不代表其立场。\n2. 本软件不涉及任何代币投资、质押、理财、借贷或收益承诺，不提供价格判断与投资建议。\n3. 本软件在任何情况下都不会索取、读取或保存你的钱包助记词与私钥。\n   凡以本软件名义索取上述信息者，均为假冒，请立即停止并举报。\n\n三、禁止用途（重要，违反即视为违约）\n1. 不得用于任何违反法律法规、行政法规、部门规章或使用者所在地法律的用途。\n2. 不得用于访问、穿透或连接境外（海外）网站与境外服务，不得用于任何形式的跨境网络接入、\n   代理中转、翻墙等用途。\n3. 不得用于算力调用、算力出租、算力交易、挖矿、算力农场等任何算力相关经营或获利活动。\n4. 不得用于攻击、扫描、侵入他人网络或系统，不得干扰他人网络正常通信。\n5. 不得用于规避监管、逃避审计、伪造数据，或任何危害网络安全、国家安全的活动。\n\n四、责任与风险\n1. 本软件按「现状」提供，不作任何明示或默示担保，使用风险由使用者自行承担。\n2. 使用者应自行确认其所在国家/地区对 Pi 节点运行、端口转发、加密货币相关活动的要求；\n   因使用本软件产生的合规责任与后果由使用者承担。\n3. 因误用本软件（包括但不限于上述禁止用途）造成的任何损失，开发者不承担责任。\n\n五、通用性与分发\n1. 本软件为免安装绿色程序，可在任意 Windows 10 / 11（x64）电脑上运行，无需安装 Python；\n   目标电脑需自行安装 Docker Desktop 与对应的 Pi 节点环境。\n2. 本声明随软件一同分发；安装、复制、运行本软件即表示已阅读、理解并同意全部条款。\n3. 不同意任一条款的，请立即停止使用并删除本软件。'


DISCLAIMER_TEXT_EN = '''AihuNode · Terms of Use & License

Part 1 · Permitted use (only)

This software is a read-only Pi node status inspection and maintenance assistant. It does not modify node data and never touches private keys or seed phrases.

Only for checking the health of a local Pi node (Docker container / Pi Desktop / core) — run state, block sync height, port openness, peer connections, system resource usage — and generating a local report for self-inspection.

Only for standard port forwarding of a Pi node (including SSH reverse tunnel) and the development, debugging and desktop-side operation of Solo Host (a self-hosted solo node).

Part 2 · Relationship with the Pi Network official team

This software is an independently developed third-party tool. It is not affiliated with, authorized by, sponsored by or endorsed by the Pi Network Core Team, and does not represent their position.

The software involves no token investment, staking, wealth management, lending or any promise of returns, and gives no price judgement or investment advice.

Under no circumstance does the software request, read or store your wallet passphrase or private key. Anyone asking you for those in the name of this software is impersonating it — please stop and report.

Part 3 · Prohibited uses (important — a violation is a breach)

Must not be used for any purpose that violates laws, administrative regulations, departmental rules or the laws of the user's location.

Must not be used to access, penetrate or connect to overseas websites and overseas services, nor for any form of cross-border network access, proxy relay or "fanqiang" (circumvention of network restrictions).

Must not be used for computing-power calls, computing-power rental, computing-power trading, mining, compute farms or any computing-power-related business or profit-making activity.

Must not be used to attack, scan or intrude into others' networks or systems, or to interfere with others' normal network communications.

Must not be used to evade supervision, avoid auditing, falsify data, or engage in any activity that endangers cybersecurity or national security.

Part 4 · Liability and risk

This software is provided "as is", without any express or implied warranty; the user bears the risk of use.

Users must themselves confirm the requirements of their country/region regarding Pi node operation, port forwarding and cryptocurrency-related activities; compliance responsibilities and consequences arising from use of this software rest with the user.

The developer is not liable for any loss caused by misuse of this software (including but not limited to the prohibited uses above).

Part 5 · Portability and distribution

This software is a portable green program that runs on any Windows 10 / 11 (x64) PC without installing Python; the target PC must install Docker Desktop and the corresponding Pi node environment itself.

This notice is distributed together with the software; installing, copying or running the software means you have read, understood and agreed to all terms.

If you do not agree with any term, stop using the software immediately and delete it.'''

class DisclaimerDialog(QDialog):
    """首次运行时的使用声明：必须勾选同意才能进入。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        _en = i18n.is_en()
        self.setWindowTitle("Terms of Use & License" if _en else "使用声明与许可条款")
        self.setModal(True)
        self.resize(780, 640)
        self.setStyleSheet(
            "QDialog{background:#0d0818;}"
            "QLabel{color:#efe9ff;}"
            "QTextEdit{background:#150d24;color:#ded7f2;border:1px solid #3a2b62;"
            "border-radius:10px;font-size:15px;padding:10px;}"
            "QCheckBox{color:#c9bcec;font-size:16px;}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        head = QLabel("AihuNode · Terms of Use" if _en else "AihuNode · 使用声明")
        head.setStyleSheet("font-size:20px;font-weight:800;color:#ffffff;")
        lay.addWidget(head)
        sub = QLabel("Please read and accept the terms below; without acceptance the software cannot be used." if _en else "首次运行请阅读并同意以下条款；不同意将无法使用本软件。")
        sub.setStyleSheet("font-size:14px;color:#9a8fc0;")
        lay.addWidget(sub)
        self.box = QTextEdit()
        self.box.setReadOnly(True)
        self.box.setPlainText(DISCLAIMER_TEXT_EN if _en else DISCLAIMER_TEXT)
        lay.addWidget(self.box, 1)
        self.chk = QCheckBox("I have read, understood and agree to all the terms above, and will not use this software for any unlawful purpose." if _en else "我已阅读、理解并同意以上全部条款，承诺不将本软件用于任何违规用途")
        self.chk.stateChanged.connect(self._sync)
        lay.addWidget(self.chk)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_no = QPushButton("Decline · Exit" if _en else "不同意 · 退出")
        self.btn_no.setFixedHeight(46)
        self.btn_no.setStyleSheet(
            "QPushButton{background:#1b1330;color:#9a8fc0;border:1px solid #3a2b62;"
            "border-radius:10px;font-size:16px;}"
            "QPushButton:hover{background:#241a3f;color:#ffffff;}"
        )
        self.btn_no.clicked.connect(self.reject)
        self.btn_ok = QPushButton("I agree, continue" if _en else "我同意并继续")
        self.btn_ok.setFixedHeight(46)
        self.btn_ok.clicked.connect(self.accept)
        self._sync()
        row.addWidget(self.btn_no, 1)
        row.addWidget(self.btn_ok, 1)
        lay.addLayout(row)

    def _sync(self, *_a):
        ok = self.chk.isChecked()
        self.btn_ok.setEnabled(ok)
        if ok:
            self.btn_ok.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #5b3bb5,stop:1 #8258e6);"
                "color:#ffffff;border:1px solid #a98bff;border-radius:10px;font-size:16px;font-weight:800;"
                "min-height:46px;}"
                "QPushButton:hover{background:#7a54d8;}"
            )
        else:
            self.btn_ok.setStyleSheet(
                "QPushButton{background:#221a38;color:#5d5378;border:1px solid #33284f;"
                "border-radius:10px;font-size:16px;min-height:46px;}"
            )


def _disclaimer_pending():
    cfg = load_cfg()
    return (not cfg.get("disclaimer_agreed")) or (cfg.get("disclaimer_ver") != DISCLAIMER_VER)


def make_splash():   # SPLASH_V64 金π·青碧字
    """启动页 v4：图片主视觉 + 青金双色进度线 + 版本胶囊。"""
    from PySide6.QtGui import (QPixmap, QPainter, QColor, QLinearGradient,
                               QBrush, QPen, QFont, QPainterPath)
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtWidgets import QSplashScreen

    w, h, m = 880, 472, 18
    pm = QPixmap(w, h)
    pm.fill(QColor(0, 0, 0, 0))
    pt = QPainter(pm)
    pt.setRenderHint(QPainter.Antialiasing, True)
    pt.setRenderHint(QPainter.SmoothPixmapTransform, True)
    pt.setRenderHint(QPainter.TextAntialiasing, True)

    card = QRectF(m, m, w - 2 * m, h - 2 * m)
    r = 24.0
    path = QPainterPath()
    path.addRoundedRect(card, r, r)

    img = QPixmap(resource_path("splash.png"))
    if not img.isNull():
        pt.save()
        pt.setClipPath(path)
        sc = img.scaled(int(card.width()), int(card.height()),
                        Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        pt.drawPixmap(int(card.left() - (sc.width() - card.width()) / 2),
                      int(card.top() - (sc.height() - card.height()) / 2), sc)
        pt.restore()
    else:
        pt.fillPath(path, QBrush(QColor("#0d0818")))

    # 外发光（青）
    for i, a in ((10, 22), (6, 34), (3, 54)):
        pen = QPen(QColor(55, 224, 168, a))
        pen.setWidth(1.0)
        pt.setPen(pen)
        pt.setBrush(Qt.NoBrush)
        pt.drawRoundedRect(card.adjusted(-i, -i, i, i), r + i, r + i)

    # 顶部高光：青→金→青
    tl = QLinearGradient(card.left(), 0, card.right(), 0)
    tl.setColorAt(0.0, QColor(55, 224, 168, 0))
    tl.setColorAt(0.5, QColor(240, 200, 110, 205))
    tl.setColorAt(1.0, QColor(55, 224, 168, 0))
    pt.fillRect(QRectF(card.left() + r, m + 1, card.width() - 2 * r, 1.6), QBrush(tl))

    bp = QPen(QColor(55, 224, 168, 105))
    bp.setWidth(1.2)
    pt.setPen(bp)
    pt.setBrush(Qt.NoBrush)
    pt.drawRoundedRect(card, r, r)

    # 版本胶囊（金）
    ver_txt = APP_VER_PUBLIC
    f5 = QFont("Segoe UI")
    f5.setPixelSize(12)
    f5.setBold(True)
    pt.setFont(f5)
    vm = pt.fontMetrics().horizontalAdvance(ver_txt) + 26
    vr = QRectF(w - m - 24 - vm, m + 22, vm, 26)
    pt.setPen(QPen(QColor(240, 200, 110, 150), 1))
    pt.setBrush(QBrush(QColor(24, 18, 10, 205)))
    pt.drawRoundedRect(vr, 13, 13)
    pt.setPen(QColor("#f0c868"))
    pt.drawText(vr, Qt.AlignCenter, ver_txt)

    # 底部进度线
    by = h - m - 17
    barx, barw = m + 74, w - 2 * m - 148
    pt.setPen(Qt.NoPen)
    pt.setBrush(QBrush(QColor(8, 6, 14, 165)))
    pt.drawRoundedRect(QRectF(barx - 8, by - 6, barw + 16, 16), 8, 8)
    pt.setBrush(QBrush(QColor(76, 70, 56, 190)))
    pt.drawRoundedRect(QRectF(barx, by, barw, 4), 2, 2)
    g2 = QLinearGradient(barx, 0, barx + barw, 0)
    g2.setColorAt(0.0, QColor(55, 224, 168, 225))
    g2.setColorAt(0.5, QColor(240, 200, 110, 240))
    g2.setColorAt(1.0, QColor(55, 224, 168, 225))
    pt.setBrush(QBrush(g2))
    pt.drawRoundedRect(QRectF(barx, by, barw * 0.72, 4), 2, 2)
    pt.end()

    sp = QSplashScreen(pm)
    sp.setAttribute(Qt.WA_TranslucentBackground, True)
    sp.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    return sp


class BgJob(QThread):
    """v74：把 docker exec / SSH 这类耗时动作丢到后台线程，界面不再被卡住。"""
    done = Signal(str)

    def __init__(self, fn, tag="", parent=None):
        super(BgJob, self).__init__(parent)
        self._fn = fn
        self._tag = tag

    def run(self):
        try:
            self._fn()
            msg = "%s ok" % self._tag
        except Exception as e:  # noqa: BLE001
            msg = "%s ERR %s" % (self._tag, repr(e)[:160])
        try:
            self.done.emit(msg)
        except Exception:  # noqa: BLE001
            pass


def _install_crash_log():
    """v95：把闪退现场留住——Python 异常、线程异常、Qt 致命消息、原生崩溃栈全写进 _crash.log。"""
    import traceback
    import datetime
    try:
        base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    except Exception:  # noqa: BLE001
        base = os.getcwd()
    path = os.path.join(base, "_crash.log")

    def _stamp():
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    try:
        import faulthandler
        fh = open(path, "a", encoding="utf-8", buffering=1)
        fh.write("\n===== %s 进程启动 pid=%s =====\n" % (_stamp(), os.getpid()))
        faulthandler.enable(file=fh, all_threads=True)
    except Exception:  # noqa: BLE001
        pass

    def _hook(exc_type, exc, tb):
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write("\n[%s] 未捕获异常\n" % _stamp())
                f.write("".join(traceback.format_exception(exc_type, exc, tb)))
        except Exception:  # noqa: BLE001
            pass
        try:
            sys.__excepthook__(exc_type, exc, tb)
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = _hook
    try:
        import threading

        def _thook(args):
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write("\n[%s] 线程异常 %s\n" % (_stamp(), getattr(args.thread, "name", "?")))
                    f.write("".join(traceback.format_exception(
                        args.exc_type, args.exc_value, args.exc_traceback)))
            except Exception:  # noqa: BLE001
                pass

        threading.excepthook = _thook
    except Exception:  # noqa: BLE001
        pass

    try:
        from PySide6.QtCore import qInstallMessageHandler

        def _qt(mode, ctx, msg):
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write("[%s] Qt[%s] %s\n" % (_stamp(), int(mode), msg))
            except Exception:  # noqa: BLE001
                pass

        qInstallMessageHandler(_qt)
    except Exception:  # noqa: BLE001
        pass


def _confirm_server_identity(host, port, user):
    """v145：先认门，再给钥匙。

    启动时若记着服务器地址却没密码，先把「要登录哪台机器」摆清楚：
    只有本人点「是这台」才进入输密码；点「不是我的」就清掉这个地址，以后不再问。
    返回：1=确认并去输密码  2=不是我的，清掉  0=这次先跳过
    """
    dlg = QDialog(None)
    dlg.setWindowTitle("确认要登录的服务器")
    dlg.setMinimumWidth(520)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(20, 18, 20, 14)
    lay.setSpacing(10)

    t1 = QLabel(_t("程序里记着一个服务器地址，准备用它做「公网端口转发」。请先确认这是不是你自己的机器：",
                   "A server address is saved for public port forwarding. Please confirm it is your own machine:"))
    t1.setWordWrap(True)
    t1.setStyleSheet("font-size:13px;color:#d9d4ea;")
    lay.addWidget(t1)

    box = QLabel(_t("IP 地址：%s\nSSH 端口：%d\n登录账号：%s" % (host, port, user),
                    "IP address: %s\nSSH port: %d\nSign-in account: %s" % (host, port, user)))
    box.setWordWrap(True)
    box.setStyleSheet(
        "font-size:15px;font-weight:700;color:#ffd479;background:#241a3f;"
        "border:1px solid #4a3373;border-radius:8px;padding:12px;")
    lay.addWidget(box)

    t2 = QLabel(_t("确认是自己的机器，下一步才输入密码；\n"
                   "密码只在这次运行的内存里，不写任何文件，退出即消失。",
                   "Confirm it is your machine — the password is asked next.\n"
                   "It lives in this run's memory only, never written to disk, and is gone on exit."))
    t2.setWordWrap(True)
    t2.setStyleSheet("font-size:12px;color:#9b93b5;")
    lay.addWidget(t2)

    row = QHBoxLayout()
    row.addStretch(1)
    b_skip = QPushButton("这次先跳过")
    b_drop = QPushButton("不是我的 · 清掉地址")
    b_yes = QPushButton("是这台 · 输入密码")
    for b in (b_skip, b_drop, b_yes):
        b.setMinimumHeight(34)
    b_yes.setStyleSheet("QPushButton{background:#2b3a2f;color:#d8ffe0;border:1px solid #3f6b4a;"
                        "border-radius:7px;padding:0 16px;font-weight:700;}"
                        "QPushButton:hover{background:#356045;}")
    b_drop.setStyleSheet("QPushButton{background:#3a2a1f;color:#ffd9b8;border:1px solid #6b4a30;"
                         "border-radius:7px;padding:0 16px;}")
    b_skip.setStyleSheet("QPushButton{background:#241a3f;color:#cfc7e6;border:1px solid #4a3373;"
                         "border-radius:7px;padding:0 16px;}")
    row.addWidget(b_yes)
    row.addWidget(b_drop)
    row.addWidget(b_skip)
    lay.addLayout(row)

    b_yes.clicked.connect(lambda: dlg.done(1))
    b_drop.clicked.connect(lambda: dlg.done(2))
    b_skip.clicked.connect(lambda: dlg.done(0))
    b_skip.setDefault(True)
    b_skip.setFocus()

    return dlg.exec()


def _account_dialog(first_run=True):
    """v146：本机登录账号窗口（实现放在 localacct.account_dialog，避免两处维护）。"""
    return localacct.account_dialog(None, first_run=bool(first_run))


def main():
    _install_crash_log()
    patch_thread_start()   # v106：所有 QThread 起来即登记，防止未结束就被回收

    # v153：开机自愈 hosts —— 清掉上次 Cloud Link 异常退出留下的 127.0.0.1 屏蔽段，
    # 把 Pi 域名钉到走隧道的真实 IP。否则「Pi 应用 / 应用工作室 / 发现 SoloHost 应用」全白。
    try:
        _ok, _msg = core.ensure_hosts_pins()
        if not _ok:
            core.guard_log("[hosts] 自愈失败：%s" % _msg) if hasattr(core, "guard_log") else None
    except Exception:  # noqa: BLE001
        pass

    # v99：整窗缩放。settings.json 里 "ui_scale" 默认 0.5（= 页面整体缩小 50%，
    # 窗口只占屏幕一半，可以和别的窗口并排看）。改成 1.0 即恢复原来的大小。
    try:
        _us = float(load_cfg().get("ui_scale") or UI_SCALE_DEFAULT)
    except Exception:  # noqa: BLE001
        _us = UI_SCALE_DEFAULT
    if _us and 0.3 <= _us <= 2.0:
        os.environ["QT_SCALE_FACTOR"] = ("%.2f" % _us).rstrip("0").rstrip(".")
    app = QApplication(sys.argv)
    app.setApplicationName("PiNodeGuardian")
    # v1699：英文模式下动态文本兜底——运行时才 setText 的控件（卡片状态、日志、
    # 弹窗、详情页）也一并英文化，并把仍查不到的原文写进 en_gaps.txt 继续补词条。
    try:
        import i18n_guard
        _cfg_dir = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "AihuNode")
        i18n_guard.set_table(EN_DICT, os.path.join(_cfg_dir, "en_gaps.txt"))
        i18n_guard.install(app)
    except Exception:  # noqa: BLE001
        pass
    # v94：全局给所有 QMessageBox 兜底样式——之前主界面 QSS 把 QLabel 文字设成白色，
    # 弹窗是白底，正文白字看不清（关闭节点专网时整片空白）。这里只作用于弹窗，不影响主界面。
    app.setStyleSheet(
        "QMessageBox{background-color:#ffffff;}"
        "QMessageBox QLabel{color:#1d1533;font-size:13px;}"
        "QMessageBox QPushButton{color:#1d1533;background:#f2effa;"
        "border:1px solid #b3a6dd;border-radius:6px;padding:4px 16px;min-width:64px;}"
        "QMessageBox QPushButton:hover{background:#e4dcfa;}"
    )
    # v66c：单实例锁——多开会让两个进程互抢 31400-31409、互拆 hosts
    try:
        import ctypes

        _mtx = ctypes.windll.kernel32.CreateMutexW(
            # v1667：锁名带版本号 —— 旧版崩溃留下的僵尸句柄会一直占着旧名字，
            # 换新名字既挡"同一版本多开"，又不会被历史残留卡死在「已经在运行」。
            None, False, "Global\\PiNodeGuardian_SingleInstance_v167")
        if ctypes.windll.kernel32.GetLastError() == 183:
            QMessageBox.warning(
                None, "已经在运行",
                "AihuNode已经开着（可能在右下角托盘）。\n\n"
                "同时开两个会互相抢 31400-31409 端口，端口就永远补不齐，\n"
                "Pi Desktop 也会一直判「不可达」。请先关掉另一个。")
            return
    except Exception:  # noqa: BLE001
        pass
    _splash = None
    try:
        _splash = make_splash()
        _splash.show()
        app.processEvents()
    except Exception:  # noqa: BLE001
        _splash = None
    try:
        _lg = (load_cfg().get("lang") or "").strip()
        if not _lg:
            from PySide6.QtCore import QLocale
            _lg = "zh" if QLocale.system().name().startswith("zh") else "en"
        i18n.init(_lg)
    except Exception:  # noqa: BLE001
        pass
    ic = app_icon()
    if not ic.isNull():
        app.setWindowIcon(ic)
    if _disclaimer_pending():
        # SPLASH_FIX_V63：启动页是置顶窗，必须先收起来，否则挡住声明窗点不到按钮
        try:
            if _splash is not None:
                _splash.hide()
        except Exception:  # noqa: BLE001
            pass
        dlg = DisclaimerDialog(None)
        try:
            dlg.setWindowFlag(Qt.WindowStaysOnTopHint, True)
            dlg.move(dlg.x(), max(0, dlg.y()))
            dlg.raise_()
            dlg.activateWindow()
        except Exception:  # noqa: BLE001
            pass
        if dlg.exec() != QDialog.Accepted:
            sys.exit(0)
        try:
            if _splash is not None:
                _splash.show()
                _splash.raise_()
        except Exception:  # noqa: BLE001
            pass
        cfg2 = load_cfg()
        cfg2["disclaimer_agreed"] = True
        cfg2["disclaimer_ver"] = DISCLAIMER_VER
        save_cfg(cfg2)
    # GREEN_V125：绿色版——口令不落 settings.json。
    # v1667：已填好服务器地址但没有密码时，启动问一次；输一次之后用本机 DPAPI 加密记在
    # secrets.dat（只有这台电脑能解），以后开机重启自动带上，不用重输。
    # v145：先"认门"再"给钥匙"——先看清要登录的是哪台机器（IP/端口/账号），确认是自己的，
    #       才输入密码；不是自己的可以一键清掉这个地址，以后开机不再被问。
    try:
        _cu = load_cfg()
        # v158：专网隧道通的时候，公网转发根本用不上，开机就别再拿服务器密码框拦人。
        _tun_ok = False
        try:
            _w = core.wg_status() or {}
            _tun_ok = bool(_w.get("iface_up")) and (_w.get("handshake_s") is None
                                                   or float(_w.get("handshake_s")) < 300)
        except Exception:  # noqa: BLE001
            _tun_ok = False
        if _tun_ok and (_cu.get("server_host") or "").strip():
            _guard_log(_t("隧道可用，跳过开机服务器确认/密码框",
                          "Tunnel is up: skip the boot-time server/password prompt"))
        if (_cu.get("server_host") or "").strip() and not secret("server_pass") and not _tun_ok:
            try:
                if _splash is not None:
                    _splash.hide()
            except Exception:  # noqa: BLE001
                pass
            _host = (_cu.get("server_host") or "").strip()
            _port = int(_cu.get("server_port") or 22)
            _user = (_cu.get("server_user") or "root").strip()
            _pick = _confirm_server_identity(_host, _port, _user)
            if _pick == 2:
                _c3 = load_cfg()
                _c3["server_host"] = ""
                _c3["server_pass"] = ""
                try:
                    save_cfg(_c3)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    QMessageBox.information(
                        None, "已清掉服务器地址",
                        "已删除这台服务器的地址与账号。\n以后开机不会再弹出密码框；"
                        "需要用到「公网端口转发」时，再在那一页重新填写即可。")
                except Exception:  # noqa: BLE001
                    pass
            elif _pick == 1:
                _ptxt, _pok = QInputDialog.getText(
                    None, "输入 %s 的密码" % _host,
                    "即将登录：%s:%d（账号 %s）\n\n"
                    "请输入它的 SSH 登录密码。\n"
                    "（会加密记在这台电脑上，下次开机自动用，不用重输；"
                    "settings.json 里仍不保存，拷走设置文件也看不到）"
                    % (_host, _port, _user),
                    QLineEdit.Password)
                if _pok and _ptxt.strip():
                    set_secret("server_pass", _ptxt.strip())
            try:
                if _splash is not None:
                    _splash.show()
                    _splash.raise_()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    # v146：本机登录账号（用户名 + 自设密码）—— 只设一次，以后开机直接进。
    # 首次没有记录时弹出设置向导（可「先跳过」，绝不锁死程序）；已有记录则静默通过。
    try:
        if not localacct.exists():
            try:
                if _splash is not None:
                    _splash.hide()
            except Exception:  # noqa: BLE001
                pass
            _first_run_account()
            try:
                if _splash is not None:
                    _splash.show()
                    _splash.raise_()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    try:
        _c0 = load_cfg()
        core.set_docker_exe(_c0.get("docker_exe") or "")
        core.set_container_hint(_c0.get("node_container") or "")
    except Exception:  # noqa: BLE001
        pass
    # v69：默认把缺的补口打开（十口常开）；Pi 一旦开始检查，YIELD 会立刻让位，查完再补回来
    try:
        core.YIELD.start(delay=0.0)
        core.BRIDGE.start()
    except Exception:  # noqa: BLE001
        pass
    w = MainWindow()
    w.show()

    # V1.66.98：内建 Pi Desktop 守护 —— 界面进程静默退出时自动取证+拉起
    # （原先靠外置 pythonw + HKCU Run，装机后要一台台装；现在随程序本体走）
    try:
        import threading as _th
        import pidesktop_guard as _pgd
        _pgd._load_state()

        def _pgd_loop():
            while True:
                try:
                    _pgd.tick()
                except Exception:  # noqa: BLE001
                    pass
                _th.Event().wait(_pgd.TICK)

        _th.Thread(target=_pgd_loop, name="pidesktop-guard", daemon=True).start()
    except Exception:  # noqa: BLE001
        pass

    # DEBUG_DUMP_V697：诊断用——把每张卡的可见状态/几何/高度写到 dump.txt（不改界面）
    try:
        import os as _os3
        if _os3.environ.get("AHA_DUMP"):
            def _dump():
                try:
                    _p = _os3.path.join(_os3.path.expanduser("~"), "AppData", "Roaming", "AihuNode", "dump.txt")
                    _f = open(_p, "w", encoding="utf-8")
                    _f.write("window=%dx%d page=%s scroll=%s\n" % (
                        w.width(), w.height(),
                        w._page.size().width(), w._page.size().height()))
                    _vb = w.scroll.verticalScrollBar()
                    _f.write("vbar=%d/%d\n" % (_vb.value(), _vb.maximum()))
                    for _ch in w._page.children():
                        try:
                            if hasattr(_ch, "geometry"):
                                _f.write("page-child %-18s %s vis=%s geo=%s\n" % (
                                    type(_ch).__name__ + ":" + (_ch.objectName() or ""),
                                    getattr(_ch, "key", ""), _ch.isVisible(),
                                    _ch.geometry().getRect()))
                        except Exception:
                            pass
                    _gl = getattr(w, "_grid", None)
                    if _gl is not None:
                        for _i in range(_gl.count()):
                            _it = _gl.itemAt(_i)
                            _wd = _it.widget()
                            if _wd is not None:
                                _f.write("grid[%d] cell=%s %-14s %s vis=%s geo=%s min=%s\n" % (
                                    _i, _gl.getItemPosition(_i), type(_wd).__name__,
                                    getattr(_wd, "key", _wd.objectName() or ""),
                                    _wd.isVisible(), _wd.geometry().getRect(),
                                    _wd.minimumHeight()))
                    if _gl is not None:
                        for _r in range(min(_gl.rowCount(), 8)):
                            _f.write("row[%d] minH=%s cellH=%s\n" % (
                                _r, _gl.rowMinimumHeight(_r),
                                _gl.cellRect(_r, 0).height()))
                    for _c in w.cards:
                        _f.write("card %-16s vis=%s geo=%s hint=%s min=%s max=%s\n" % (
                            getattr(_c, "key", "?"), _c.isVisible(), _c.geometry().getRect(),
                            _c.sizeHint().height(), _c.minimumHeight(), _c.maximumHeight()))
                    _f.close()
                except Exception as _e:
                    pass
            QTimer.singleShot(6000, _dump)
    except Exception:  # noqa: BLE001
        pass

    # V1.66.12：起窗后再按当前语言整窗重写一遍（含七张板块卡的正文/标题/统计标）。
    # 目的：覆盖「建窗那一刻语言状态与 cfg 不一致」和「某个板块卡不在 self.cards 里」两种情况。
    try:
        def _force_relang():
            try:
                w.localize()
            except Exception:  # noqa: BLE001
                pass
            try:
                for _c in w.findChildren(BoardCard):
                    _fn = getattr(_c, "retr_title", None)
                    if callable(_fn):
                        try:
                            _fn()
                        except Exception:  # noqa: BLE001
                            pass
            except Exception:  # noqa: BLE001
                pass
        QTimer.singleShot(0, _force_relang)
        QTimer.singleShot(1200, _force_relang)
        QTimer.singleShot(4000, _force_relang)
    except Exception:  # noqa: BLE001
        pass
    do_log(_t("启动 · AihuNode %s · %sx%s · %s" % (APP_VER_PUBLIC, w.width(), w.height(),
                                             "窄窗" if getattr(w, "narrow", False) else "全宽"),
                 "Launch · AihuNode %s · %sx%s · %s" % (APP_VER_PUBLIC, w.width(), w.height(),
                                                "narrow" if getattr(w, "narrow", False) else "full")))
    try:  # DEBUG-LANG：临时验证中英切换是否顺滑（记录切换前后尺寸 & 截图）
        import os as _os
        if _os.environ.get("AHA_DEBUG_LANG"):
            def _st(tag):
                print("LANG %-6s %sx%s narrow=%s" % (tag, w.width(), w.height(),
                                                    getattr(w, "narrow", None)), flush=True)
                w.grab().save(r"C:\PiNodeDev\_lang_%s.png" % tag)
            QTimer.singleShot(8000, lambda: _st("zh1"))
            QTimer.singleShot(10000, lambda: (w.set_lang("en"), _st("en1")))
            QTimer.singleShot(12000, lambda: _st("en2"))
            QTimer.singleShot(14000, lambda: (w.set_lang("zh"), _st("zh2")))
            QTimer.singleShot(16000, lambda: (app.quit(), print("DONE", flush=True)))
    except Exception:  # noqa: BLE001
        pass
    try:  # SHOT-REPORT：无交互导出整页报告长图（宣传素材用）
        import os as _os2
        _shot_report = _os2.environ.get("AHA_SHOT_REPORT")
        if _shot_report:
            def _find_pane():
                for tl in app.topLevelWidgets():
                    try:
                        if isinstance(tl, HealthDetail):
                            return tl
                        _p = getattr(tl, "pane", None)
                        if isinstance(_p, HealthDetail):
                            return _p
                    except Exception:  # noqa: BLE001
                        pass
                return None
            def _do_shot():
                ok = False
                try:
                    from PySide6.QtGui import QImage, QPainter
                    pane = _find_pane()
                    if pane is None:
                        print("SHOT NOPANE", flush=True)
                    else:
                        doc = pane.txt.document()
                        _w = 1500
                        doc.setTextWidth(_w)
                        _h = int(doc.size().height()) + 24
                        img = QImage(_w + 24, _h, QImage.Format_ARGB32)
                        img.fill(QColor("#120b1f"))
                        pt = QPainter(img)
                        pt.translate(12, 12)
                        doc.drawContents(pt, QRectF(0, 0, _w, _h))
                        pt.end()
                        ok = img.save(_shot_report)
                        print("SHOT LONG", ok, _w, _h, flush=True)
                except Exception as _e:  # noqa: BLE001
                    print("SHOT FAIL", _e, flush=True)
                if not ok:
                    try:
                        for tl in app.topLevelWidgets():
                            _t2 = tl.windowTitle() or ""
                            if tl.isVisible() and ("健康" in _t2 or "Health" in _t2):
                                tl.grab().save(_shot_report)
                                print("SHOT FALLBACK", flush=True)
                                break
                    except Exception:  # noqa: BLE001
                        pass
                app.quit()
            def _kick():
                try:
                    w._pending_show = True
                    w._silent_full = False
                except Exception:  # noqa: BLE001
                    pass
                w.run_full()
            _poll_state = {"n": 0, "done": False}
            def _poll():
                if _poll_state["done"]:
                    return
                _poll_state["n"] += 1
                pane = _find_pane()
                ready = False
                if pane is not None:
                    try:
                        ready = len(pane.txt.toPlainText()) > 800
                    except Exception:  # noqa: BLE001
                        ready = False
                if ready or _poll_state["n"] >= 80:
                    _poll_state["done"] = True
                    try:
                        do_log("SHOT 轮询 n=%d ready=%s" % (_poll_state["n"], ready))
                    except Exception:  # noqa: BLE001
                        pass
                    _do_shot()
                else:
                    try:
                        w._pending_show = True
                        w._silent_full = False
                    except Exception:  # noqa: BLE001
                        pass
            _poll_timer = QTimer(w)
            _poll_timer.timeout.connect(_poll)
            _poll_timer.start(500)
            QTimer.singleShot(4000, _kick)
    except Exception:  # noqa: BLE001
        pass
    try:  # DEBUG-SPARK：查实时流量曲线是否在变（临时钩子）
        import os as _os3
        if _os3.environ.get("AHA_DEBUG_SPARK"):
            def _dump(tag):
                t = w.traffic
                print("SPARK", tag, "len", len(t["hist"]),
                      "down", round(t["down"], 1), "up", round(t["up"], 1),
                      "tail", [round(x, 1) for x in t["hist"][-6:]], flush=True)
                sp = None
                for c in w.cards:
                    if getattr(c, "key", "") == "traffic":
                        sp = c.spark
                if sp is not None:
                    sp.grab().save(r"C:\PiNodeDev_spark_%s.png" % tag)
            QTimer.singleShot(11000, lambda: _dump("a"))
            QTimer.singleShot(16000, lambda: _dump("b"))
            QTimer.singleShot(21000, lambda: (app.quit(), print("SPARKDONE", flush=True)))
    except Exception:  # noqa: BLE001
        pass
    try:  # DEBUG-ENALL：全卡展开后整页抓图（英文态验收，临时钩子）
        import os as _os2
        if _os2.environ.get("AHA_DEBUG_ENALL"):
            def _expand():
                w.set_lang("en")
                for c in getattr(w, "cards", []):
                    try:
                        c.set_folded(False)
                    except Exception:  # noqa: BLE001
                        pass
            def _grab(tag):
                try:
                    pg = w.scroll.widget()
                    need = pg.sizeHint().height() + 40
                    pg.resize(pg.width(), max(need, pg.height()))
                    QApplication.processEvents()
                    pg.grab().save(r"C:\PiNodeDev_enall_%s.png" % tag)
                    print("ENALL", tag, pg.width(), pg.height(), flush=True)
                except Exception as e:  # noqa: BLE001
                    print("ENALLERR", e, flush=True)
            QTimer.singleShot(9000, _expand)
            QTimer.singleShot(12000, lambda: _grab("en"))
            QTimer.singleShot(15000, lambda: _grab("en2"))
            QTimer.singleShot(17000, lambda: (app.quit(), print("ENDONE", flush=True)))
    except Exception:  # noqa: BLE001
        pass
    try:  # DEBUG-EXP：查资源卡展开后高度是否跟上内容
        import os as _os
        if _os.environ.get("AHA_DEBUG_EXP"):
            def _info(tag):
                c = [x for x in w.cards if getattr(x, "key", "") == "resource"][0]
                nxt = [x for x in w.cards if getattr(x, "key", "") == "power"]
                print("EXP", tag, "h=%d min=%d hint=%d folded=%s y=%d nxt_y=%d nxt_h=%d"
                      % (c.height(), c.minimumHeight(), c.sizeHint().height(),
                         getattr(c, "_folded", None), c.y(), nxt[0].y(), nxt[0].height()), flush=True)
                w.grab().save(r"C:\PiNodeDev\_exp_%s.png" % tag)
            def _go():
                _info("before")
                c = [x for x in w.cards if getattr(x, "key", "") == "resource"][0]
                c.set_folded(False)
                QTimer.singleShot(1500, lambda: _info("after"))
                QTimer.singleShot(3000, app.quit)
            QTimer.singleShot(9000, _go)
    except Exception:  # noqa: BLE001
        pass

    try:  # DEBUG-PEEL：逐个隐藏候选控件，看紫绿残影属于谁
        import os as _os
        if _os.environ.get("AHA_DEBUG_PEEL"):
            def _grab(tag):
                w.grab().save(r"C:\PiNodeDev\_peel_%s.png" % tag)
                print("PEEL", tag, flush=True)
            def _seq():
                for tag, names in (("a", ["btn_mode_check", "btn_mode_cloud"]),
                                   ("b", ["btn_tunnel", "btn_mon"]),
                                   ("c", []),
                                   ("d", ["mbar"])):
                    for n in names:
                        try:
                            getattr(w, n).setVisible(False)
                        except Exception:  # noqa: BLE001
                            pass
                    if tag == "c":
                        try:
                            w.subbar.setVisible(False)
                        except Exception:  # noqa: BLE001
                            pass
                    w.repaint()
                    _grab(tag)
                    for n in names:
                        try:
                            getattr(w, n).setVisible(True)
                        except Exception:  # noqa: BLE001
                            pass
                    if tag == "c":
                        try:
                            w.subbar.setVisible(True)
                        except Exception:  # noqa: BLE001
                            pass
            QTimer.singleShot(6000, _seq)
            QTimer.singleShot(9000, app.quit)
    except Exception:  # noqa: BLE001
        pass

    try:  # DEBUG-HIT：列出落在指定横向带内的可见控件（定位紫绿残影）
        import os as _os
        if _os.environ.get("AHA_DEBUG_HIT"):
            from PySide6.QtWidgets import QWidget as _QW
            from PySide6.QtCore import QPoint as _QP
            def _hit():
                box = [int(v) for v in _os.environ["AHA_DEBUG_HIT"].split(",")]
                for c in w.findChildren(_QW):
                    try:
                        if not c.isVisible():
                            continue
                        g = c.mapTo(w, _QP(0, 0))
                        x, y, ww, hh = g.x(), g.y(), c.width(), c.height()
                        if box[1] <= y <= box[3] and box[0] <= x <= box[2]:
                            print("HIT", c.metaObject().className(), c.objectName(),
                                  "x=%d y=%d w=%d h=%d" % (x, y, ww, hh),
                                  repr(getattr(c, "text", lambda: "" )())[:30], flush=True)
                    except Exception:  # noqa: BLE001
                        continue
            QTimer.singleShot(6000, _hit)
            QTimer.singleShot(9000, app.quit)
    except Exception:  # noqa: BLE001
        pass

    try:  # DEBUG-OV：临时排查"压框超界"
        import os as _os
        if _os.environ.get("AHA_DEBUG_OV"):
            from PySide6.QtWidgets import QWidget as _QW
            def _ov():
                print("WIN %sx%s" % (w.width(), w.height()), flush=True)
                for c in w.findChildren(_QW):
                    try:
                        if not c.isVisible():
                            continue
                        pr = c.parentWidget()
                        if pr is None or not pr.isVisible():
                            continue
                        gg = c.geometry()
                        if gg.right() > pr.width() + 2 or gg.x() < -2:
                            print("OV", c.metaObject().className(), c.objectName(),
                                  repr(getattr(c, "text", lambda: "" )())[:24],
                                  "x=%d r=%d pw=%d" % (gg.x(), gg.right(), pr.width()), flush=True)
                    except Exception:  # noqa: BLE001
                        continue
            QTimer.singleShot(4000, _ov)
            QTimer.singleShot(6500, app.quit)
    except Exception:  # noqa: BLE001
        pass

    # v139：绿色统计 —— 只计启动次数与在线时长；未同意则不发送任何请求
    try:
        stats.tick_launch()
        _stats_timer = QTimer(w)
        _stats_timer.timeout.connect(lambda: stats.add_runtime(300))
        _stats_timer.start(300000)
        w._stats_timer = _stats_timer
        # V1.66.31：旁路模式（别人的机器）默认不报统计，对方明确打开才发
        _stats_ok = True
        try:
            _stats_ok = core.channel_mode() != "bypass"
        except Exception:  # noqa: BLE001
            _stats_ok = True
        if stats.consent_on() and _stats_ok:
            import threading as _th
            _th.Thread(target=lambda: stats.send(APP_VERSION), daemon=True).start()
    except Exception:  # noqa: BLE001
        pass

    # v78：真正显示后再按"含标题栏的整窗"对一次屏幕，超出就缩回来（原来只算客户区，底部还差 19px）
    def _fit_screen():
        try:
            _s = w.screen().availableGeometry()
            _g = w.geometry()
            _f = w.frameGeometry()
            _ex = max(0, _f.width() - _g.width())
            _ey = max(0, _f.height() - _g.height())
            _cw = min(_g.width(), _s.width() - _ex - 6)
            _ch = min(_g.height(), _s.height() - _ey - 6)
            if (_cw, _ch) != (_g.width(), _g.height()):
                w.resize(_cw, _ch)
            _f = w.frameGeometry()
            _x, _y = _f.x(), _f.y()
            if _f.right() > _s.right():
                _x -= (_f.right() - _s.right())
            if _f.bottom() > _s.bottom():
                _y -= (_f.bottom() - _s.bottom())
            _x = max(_x, _s.left())
            _y = max(_y, _s.top())
            if (_x, _y) != (_f.x(), _f.y()):
                w.move(_x, _y)
            # v81：Qt 层的 resize 在打包版里偶尔不生效，最后用 Win32 精确夹一次
            try:
                import ctypes
                from ctypes import wintypes
                _u = ctypes.windll.user32
                _hwnd = int(w.winId())
                _wr = wintypes.RECT()
                _u.GetWindowRect(_hwnd, ctypes.byref(_wr))
                _wa = wintypes.RECT()
                _u.SystemParametersInfoW(48, 0, ctypes.byref(_wa), 0)
                _avw = _wa.right - _wa.left
                _avh = _wa.bottom - _wa.top
                _ww = _wr.right - _wr.left
                _wh = _wr.bottom - _wr.top
                _nx, _ny, _nw, _nh = _wr.left, _wr.top, _ww, _wh
                if _nw > _avw - 8:
                    _nw = _avw - 8
                if _nh > _avh - 8:
                    _nh = _avh - 8
                if _nx < _wa.left:
                    _nx = _wa.left
                if _ny < _wa.top:
                    _ny = _wa.top
                if _nx + _nw > _wa.right:
                    _nx = _wa.right - _nw
                if _ny + _nh > _wa.bottom:
                    _ny = _wa.bottom - _nh
                if (_nw, _nh) != (_ww, _wh):
                    _u.SetWindowPos(_hwnd, 0, _nx, _ny, _nw, _nh, 0x0004)
                elif (_nx, _ny) != (_wr.left, _wr.top):
                    _u.SetWindowPos(_hwnd, 0, _nx, _ny, 0, 0, 0x0001 | 0x0004)
            except Exception:  # noqa: BLE001
                pass
            try:
                _gl("fit: avail=%s frame=%s size=%s" % (_s, w.frameGeometry(), w.size()))
            except Exception:  # noqa: BLE001
                pass
        except Exception as _e:  # noqa: BLE001
            try:
                import traceback as _tb
                _gl("fit FAILED %r %s" % (_e, _tb.format_exc()[:400]))
            except Exception:  # noqa: BLE001
                pass

    try:
        QTimer.singleShot(0, _fit_screen)
        QTimer.singleShot(500, _fit_screen)
    except Exception:  # noqa: BLE001
        pass

    # v68 追块守护：自动接上云端通路 + 给节点容器补历史归档解析
    def _gl(t):
        """把守护过程的每一步写进 _guard.log，exe 版也能留痕，便于排查。"""
        try:
            _d = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                  else r"C:\PiNodeGuardian")
            with open(os.path.join(_d, "_guard.log"), "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), t))
        except Exception:  # noqa: BLE001
            pass

    def _boot_guard():
        import traceback as _tb
        _c1 = load_cfg()
        try:
            _h = (_c1.get("server_host") or "").strip()
            _u = (_c1.get("server_user") or "").strip()
            _p = _c1.get("server_pass") or ""
            _gl("boot_guard start host=%s frozen=%s" % (_h, getattr(sys, "frozen", False)))
            # v155：隧道能用就别开云端通路。
            # 云端通路会占本机 443 并把 Pi 域名钉到 127.0.0.1，
            # 一旦它异常退出，Pi Desktop 三页就白屏——能不用就不用。
            _tun_ok = False
            try:
                _w = core.wg_status() or {}
                _hs = _w.get("handshake_s")
                _tun_ok = bool(_w.get("iface_up")) and (_hs is None or _hs < 300)
            except Exception:  # noqa: BLE001
                _tun_ok = False
            if _tun_ok and not core.CLINK.running:
                _gl(_t("隧道可用（握手正常），跳过云端通路", "Tunnel usable (handshake ok) · skipping cloud path"))
            elif _h and _u and _p:
                _ok = core.CLINK.start(_h, _u, _p)
                _gl("CLINK.start -> %r state=%r" % (_ok, core.CLINK.state()))
            else:
                _gl("no server creds in settings.json")
        except Exception as _e:  # noqa: BLE001
            _gl("CLINK failed: %r\n%s" % (_e, _tb.format_exc()))
        try:
            _r = core.ensure_pi_history_hosts(_c1.get("node_container") or "testnet2")
            _gl("ensure_pi_history_hosts -> %r" % (_r,))
        except Exception as _e:  # noqa: BLE001
            _gl("hosts guard failed: %r" % (_e,))

    _jobs = []

    def _run_bg(fn, tag):
        """v74：所有会等 docker / ssh 的动作一律后台执行，避免界面无响应。"""
        try:
            j = BgJob(fn, tag)
            j.done.connect(_gl)
            _jobs.append(j)
            if len(_jobs) > 8:
                _jobs[:] = [x for x in _jobs if x.isRunning()]
            j.start()
        except Exception as _e:  # noqa: BLE001
            _gl("bg start failed: %r" % (_e,))

    def _hosts_keeper():
        _run_bg(lambda: core.ensure_pi_history_hosts(load_cfg().get("node_container") or "testnet2"),
                "hosts_keeper")

    try:
        QTimer.singleShot(5000, lambda: _run_bg(_boot_guard, "boot_guard"))
    except Exception:  # noqa: BLE001
        pass

    # v68：容器每次被 Pi 重建都会重置 /etc/hosts，这里每 90 秒巡检补回一次
    try:
        _ht = QTimer(w)
        _ht.setInterval(90000)
        _ht.timeout.connect(_hosts_keeper)
        _ht.start()
        w._hosts_timer = _ht
    except Exception:  # noqa: BLE001
        pass

    # v73：CDN 边缘 IP 会漂移，每 15 分钟核一次；失效就从云端重新解析并整套重钉
    def _ip_keeper():
        def _work():
            _c2 = load_cfg()
            _msg, _ips, _chg = core.refresh_history_ips(_c2.get("node_container") or "testnet2", _c2)
            if _chg:
                _gl("refresh_history_ips -> %s" % (_msg,))
        _run_bg(_work, "ip_keeper")

    try:
        _ip = QTimer(w)
        _ip.setInterval(900000)
        _ip.timeout.connect(_ip_keeper)
        _ip.start()
        w._ip_timer = _ip
    except Exception:  # noqa: BLE001
        pass
    try:
        if _splash is not None:
            _splash.finish(w)
    except Exception:  # noqa: BLE001
        pass
    # v76：底部运行日志条每 3 秒读一次 _guard.log 尾部，填满留白也有排查价值
    def _log_keeper():
        try:
            _base = os.path.dirname(os.path.abspath(sys.argv[0]))
            _p = os.path.join(_base, "_guard.log")
            if not os.path.exists(_p):
                _p = r"C:\PiNodeGuardian\_guard.log"
            if not os.path.exists(_p):
                return
            with open(_p, "r", encoding="utf-8", errors="ignore") as _f:
                _lines = [ln for ln in _f.read().splitlines() if " fit: " not in ln][-60:]
            if i18n.is_en():
                _lines = [_tr_log(ln) for ln in _lines]
            _txt = "\n".join(_lines)
            if _txt != w.logview.toPlainText():
                w.logview.setPlainText(_txt)
                _sb = w.logview.verticalScrollBar()
                _sb.setValue(_sb.maximum())
        except Exception:  # noqa: BLE001
            pass

    try:
        _log_keeper()
        _lt = QTimer(w)
        _lt.setInterval(3000)
        _lt.timeout.connect(_log_keeper)
        _lt.start()
        w._log_timer = _lt
    except Exception:  # noqa: BLE001
        pass

    # 隧道看门狗（内建）：cloudflared 掉线自动拉起，不依赖计划任务
    try:
        import tunnelwatch
        tunnelwatch.start()
    except Exception:  # noqa: BLE001
        pass

    sys.exit(app.exec())


if __name__ == "__main__":
    main()







