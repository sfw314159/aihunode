# -*- coding: utf-8 -*-
"""v136：WireGuard 客户端内置模块（通用版）。

设计原则（与《通用版》要求一致）：
1. 程序包里只带 **客户端安装包**，不带任何人的隧道配置、私钥、服务器信息；
2. 隧道 .conf 由用户运行时自己选文件导入，导入后存在本机固定目录，密钥不写进源码、不写进日志；
3. 安装/导入/开关全部走系统标准命令，出错只回文字，不弹异常。

用法（main.py 里调用）：
    import wgsetup
    wgsetup.installed()            -> True/False
    wgsetup.install()              -> (ok, msg)
    wgsetup.list_tunnels()         -> ["pi-desk", ...]  隧道名（服务名去掉前缀）
    wgsetup.import_conf(path)      -> (ok, msg, 隧道名)
    wgsetup.set_tunnel(name, on)   -> (ok, msg)
"""

import glob
import os
import re
import subprocess
import sys
import time

IS_WIN = sys.platform.startswith("win")
PF = os.environ.get("ProgramFiles", r"C:\Program Files")
WG_DIR = os.path.join(PF, "WireGuard")
WG_EXE = os.path.join(WG_DIR, "wireguard.exe")     # 图形/服务管理入口
WG_CLI = os.path.join(WG_DIR, "wg.exe")            # 命令行读数
MSI_NAME = "wireguard-amd64-1.1.1.msi"
SVC_PREFIX = "WireGuardTunnel$"

# 导入后的隧道配置固定放这里（本机唯一位置，换机器各自一份，不随程序分发）
CONF_HOME = os.path.join(
    os.environ.get("ProgramData", r"C:\ProgramData"), "PiNodeGuardian", "wg"
)


def _base():
    """打包后取 _MEIPASS（onedir 下等于 exe 目录），源码运行取脚本目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def msi_path():
    """找随程序打包的安装包：优先 _internal/_assets，再退到目录内任意位置。"""
    base = _base()
    cands = [
        os.path.join(base, "_assets", MSI_NAME),
        os.path.join(base, MSI_NAME),
        os.path.join(base, "assets", MSI_NAME),
    ]
    if getattr(sys, "frozen", False):
        cands.append(os.path.join(os.path.dirname(sys.executable), MSI_NAME))
    for p in cands:
        if p and os.path.exists(p):
            return p
    hit = glob.glob(os.path.join(base, "**", MSI_NAME), recursive=True)
    return hit[0] if hit else ""


def installed():
    return os.path.exists(WG_EXE)


def install(timeout=600):
    """静默安装 WireGuard 客户端。返回 (ok, 说明文字)。"""
    if installed():
        return True, "本机已安装 WireGuard"
    m = msi_path()
    if not m:
        return False, "程序包里没找到 %s" % MSI_NAME
    try:
        p = subprocess.run(
            'msiexec /i "%s" /qn /norestart' % m,
            shell=True, capture_output=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0,
        )
    except Exception as e:  # noqa: BLE001
        return False, "安装失败：%s" % str(e)[:120]
    if p.returncode in (0, 3010) and installed():
        return True, "WireGuard 客户端安装完成"
    return False, "安装失败（返回码 %s）" % p.returncode


def _sys_exe(name):
    """系统自带命令用绝对路径调用。有些启动环境（服务、计划任务、第三方拉起）
    PATH 里没有 System32，走 shell 调 sc 会直接失败，被误判成「没装隧道」。"""
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    p = os.path.join(root, "System32", name)
    return '"%s"' % p if os.path.exists(p) else name


def _run(cmd, timeout=30):
    try:
        if IS_WIN and isinstance(cmd, str):
            s = cmd.lstrip()
            if s[:2].lower() == "sc" and (len(s) == 2 or s[2] in (" ", "\t")):
                cmd = _sys_exe("sc.exe") + s[2:]
        p = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="ignore",
            creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0,
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return 127, str(e)


def list_tunnels():
    """列出本机已导入的隧道名（服务名 WireGuardTunnel$xxx -> xxx）。"""
    names = []
    code, out = _run('sc query state= all type= service', timeout=20)
    for line in (out or "").splitlines():
        m = re.search(r"SERVICE_NAME:\s*(" + re.escape(SVC_PREFIX) + r".+)", line)
        if m:
            names.append(m.group(1).split("$", 1)[1].strip())
    return sorted(set(names))


def tunnel_state(name):
    """返回 'Running' / 'Stopped' / 'Starting' / 'Stopping' / ''（不存在）。"""
    code, out = _run('sc query "%s%s"' % (SVC_PREFIX, name), timeout=15)
    txt = (out or "").upper()
    if "RUNNING" in txt:
        return "Running"
    if "START_PENDING" in txt:
        return "Starting"
    if "STOP_PENDING" in txt:
        return "Stopping"
    if "STOPPED" in txt:
        return "Stopped"
    return ""


def import_conf(path, timeout=90):
    """导入用户自选的 .conf，返回 (ok, 说明, 隧道名)。"""
    if not installed():
        return False, "还没装 WireGuard 客户端", ""
    if not path or not os.path.exists(path):
        return False, "没找到这个配置文件", ""
    name = os.path.splitext(os.path.basename(path))[0]
    name = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fa5]", "_", name) or "tunnel"
    try:
        os.makedirs(CONF_HOME, exist_ok=True)
        dst = os.path.join(CONF_HOME, name + ".conf")
        with open(path, "rb") as f:
            data = f.read()
        with open(dst, "wb") as f:
            f.write(data)
    except Exception as e:  # noqa: BLE001
        return False, "配置保存失败：%s" % str(e)[:120], ""
    # 已存在就先卸掉，避免同名服务残留
    if tunnel_state(name):
        _run('"%s" /uninstalltunnelservice "%s"' % (WG_EXE, name), timeout=40)
    code, out = _run('"%s" /installtunnelservice "%s"' % (WG_EXE, dst), timeout=timeout)
    st = tunnel_state(name)
    if st:
        # 装好即拉起
        if st != "Running":
            _run('sc start "%s%s"' % (SVC_PREFIX, name), timeout=30)
        return True, "隧道「%s」已导入并启动" % name, name
    return False, ("导入失败：%s" % (out or "").strip()[:160]), name


def set_tunnel(name, on, timeout=40):
    if not name:
        return False, "没有可操作的隧道"
    if not tunnel_state(name):
        return False, "本机还没有导入隧道配置"
    _run('sc %s "%s%s"' % ("start" if on else "stop", SVC_PREFIX, name), timeout=timeout)
    # V1.66.10.5：服务启停是异步的，sc start 返回时可能还是 START_PENDING。
    # 以前立刻读一次状态，常读成「Stopped」→ 误报「切换没生效」。这里轮询等待。
    st = tunnel_state(name)
    for _i in range(12):
        if on and st == "Running":
            break
        if (not on) and st in ("Stopped", ""):
            break
        time.sleep(1)
        st = tunnel_state(name)
    if on and st == "Running":
        return True, "隧道已开启"
    if (not on) and st in ("Stopped", ""):
        return True, "隧道已关闭（配置保留，随时可再开）"
    return False, "切换没生效，当前状态：%s" % (st or "未知")


def status():
    """给界面用的一行摘要。"""
    if not installed():
        return {"ok": False, "installed": False, "tunnels": [], "text": "未安装客户端"}
    names = list_tunnels()
    if not names:
        return {"ok": False, "installed": True, "tunnels": [], "text": "已装客户端 · 未导入隧道"}
    up = [n for n in names if tunnel_state(n) == "Running"]
    if up:
        return {"ok": True, "installed": True, "tunnels": names, "text": "已连通 · %s" % up[0]}
    return {"ok": False, "installed": True, "tunnels": names, "text": "已导入 · 未开启"}
