"""隧道看门狗（内建）：保证 cloudflared 常驻，掉线自动重拉。

设计原则：
- 不依赖 Windows 计划任务，随主程序启动，60 秒轮询一次（符合"内建调度优于系统任务"的做法）。
- 只在机器具备隧道令牌（%APPDATA%\\AihuNode\\cf_tunnel_token.txt）时工作；没有令牌就静默不动。
- 不读取令牌内容、不联网校验，只做"进程在不在 → 不在就拉起"。
- 动作写入 %APPDATA%\\AihuNode\\tunnel_watchdog.log，便于事后排查。
"""

import os
import subprocess
import sys
import threading
import time

INTERVAL = 60
_state = {"thread": None}

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)


def _log(msg):
    try:
        path = os.path.join(os.environ.get("APPDATA") or "", "AihuNode", "tunnel_watchdog.log")
        line = time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def _token_file():
    return os.path.join(os.environ.get("APPDATA") or "", "AihuNode", "cf_tunnel_token.txt")


def _base_dirs():
    dirs = []
    try:
        if getattr(sys, "_MEIPASS", None):
            dirs.append(sys._MEIPASS)
    except Exception:  # noqa: BLE001
        pass
    try:
        dirs.append(os.path.dirname(os.path.abspath(sys.argv[0])))
    except Exception:  # noqa: BLE001
        pass
    try:
        dirs.append(os.path.dirname(os.path.abspath(__file__)))
    except Exception:  # noqa: BLE001
        pass
    return dirs


def _find_exe():
    for base in _base_dirs():
        for rel in (os.path.join("_assets", "cloudflared.exe"),
                    os.path.join("_internal", "_assets", "cloudflared.exe"),
                    "cloudflared.exe"):
            path = os.path.join(base, rel)
            if os.path.isfile(path):
                return path
    # 版本目录兜底：升级后旧目录被删也能找到当前版本的 cloudflared
    try:
        import glob
        for pat in (r"C:\AihuNode_V1.66.*", r"C:\AihuNode_1.66.*", r"C:\AihuNode_爱护节点_V1.66.*"):
            for folder in sorted(glob.glob(pat), reverse=True):
                path = os.path.join(folder, "_internal", "_assets", "cloudflared.exe")
                if os.path.isfile(path):
                    return path
    except Exception:  # noqa: BLE001
        pass
    return None


def _running():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq cloudflared.exe"],
                             capture_output=True, timeout=20,
                             creationflags=_NO_WINDOW)
        raw = (out.stdout or b"").decode("utf-8", "ignore") + (out.stderr or b"").decode("utf-8", "ignore")
        return "cloudflared.exe" in raw.lower()
    except Exception:  # noqa: BLE001
        return False


def _token_dat():
    return os.path.join(os.environ.get("APPDATA") or "", "AihuNode", "cf_tunnel_token.dat")


def _decode_dat():
    """从 cf_tunnel_token.dat（SecureString 的 Clixml）解出令牌明文，仅驻留内存。"""
    path = _token_dat()
    if not os.path.isfile(path):
        return None
    quoted = "'" + path.replace("'", "''") + "'"
    script = ("$ErrorActionPreference='Stop';"
              "$s = Import-Clixml -LiteralPath " + quoted + ";"
              "$b = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($s);"
              "try { [System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }"
              " finally { [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }")
    try:
        out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                             capture_output=True, timeout=40, creationflags=_NO_WINDOW)
        text = (out.stdout or b"").decode("utf-8", "ignore")
        return text.replace("\r", "").replace("\n", "").strip() or None
    except Exception:  # noqa: BLE001
        return None


def ensure_once():
    """检查一次；返回 True 表示隧道进程在跑（含刚拉起的）。"""
    if _running():
        return True
    exe = _find_exe()
    if not exe:
        _log("失败：找不到 cloudflared.exe")
        return False

    env = dict(os.environ)
    args = [exe, "tunnel", "--no-autoupdate", "run"]
    if os.path.isfile(_token_file()):
        args += ["--token-file", _token_file()]
    elif os.path.isfile(_token_dat()):
        token = _decode_dat()
        if not token:
            _log("失败：cf_tunnel_token.dat 解不出令牌")
            return False
        # 走环境变量，令牌不出现在命令行里
        env["TUNNEL_TOKEN"] = token
    else:
        return False

    try:
        cf_log = os.path.join(os.environ.get("TEMP") or "", "cf_svc.log")
        with open(cf_log, "a", encoding="utf-8", errors="ignore") as logfh:
            subprocess.Popen(args, stdout=logfh, stderr=logfh, stdin=subprocess.DEVNULL,
                             env=env, creationflags=_NO_WINDOW | _DETACHED)
    except Exception as exc:  # noqa: BLE001
        _log("拉起失败：" + str(exc))
        return False

    time.sleep(4)
    if _running():
        _log("已拉起 cloudflared：" + exe)
        return True
    _log("拉起后进程未存活（参数或令牌可能不对）")
    return False


def _loop():
    try:
        ensure_once()
    except Exception:  # noqa: BLE001
        pass
    while True:
        time.sleep(INTERVAL)
        try:
            ensure_once()
        except Exception:  # noqa: BLE001
            pass


def _flag_path():
    return os.path.join(os.environ.get("APPDATA") or "", "AihuNode", "inapp_watchdog.flag")


def _retire_legacy():
    """交棒：写标记让外置 ps1 守护自行退出，并摘掉登录自启，避免两套同时抢着拉。"""
    try:
        with open(_flag_path(), "w", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S") + " in-app watchdog active\n")
    except Exception:  # noqa: BLE001
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
            try:
                winreg.QueryValueEx(key, "AihuNodeTunnelWatchdog")
            except OSError:
                return
            winreg.DeleteValue(key, "AihuNodeTunnelWatchdog")
            _log("已移除旧的登录自启项 AihuNodeTunnelWatchdog（改由程序内建守护）")
    except Exception:  # noqa: BLE001
        pass


def start():
    """启动看门狗线程（幂等）。"""
    if _state["thread"] is not None and _state["thread"].is_alive():
        return _state["thread"]
    _retire_legacy()
    th = threading.Thread(target=_loop, name="tunnel-watchdog", daemon=True)
    _state["thread"] = th
    th.start()
    _log("看门狗已启动（每 %d 秒检查一次）" % INTERVAL)
    return th
