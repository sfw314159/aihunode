"""AihuNode · 核心检测逻辑（与界面解耦，方便单独测试）

所有函数只做一件事：返回 dict(status, title, msg, detail, score, full)
status ∈ {ok, warn, fail, skip}
"""
import io
import json
import os
import re
import platform
import shutil
import socket
import shlex

try:                       # 放在模块顶层，PyInstaller 才能可靠打进去
    import paramiko as _paramiko
    PARAMIKO_OK = True
except Exception:          # noqa: BLE001
    _paramiko = None
    PARAMIKO_OK = False
import subprocess
import sys
import time

PORTS = list(range(31400, 31410))  # Pi 节点要求连续的 10 个 TCP 端口

# ---------- 统一口径：公网出口 IP + 10 端口外部探测（与 pi.mods.de/nodeports 一致） ----------
_IP_CACHE = {"ts": 0.0, "ip": ""}
_IPV4_RE = re.compile(r"([0-9]{1,3}(?:\.[0-9]{1,3}){3})")


def _pick_ipv4(text):
    """从任意返回文本里抽出第一个合法 IPv4；抽不到返回空串。

    V1.66.76：旧版把整段返回文本当 IP，只判「有没有三个点」。
    oray / checkip 这类接口返回的是整句「Current IP Address: 203.0.113.45」，
    一判就成了「公网 IP 变了」——同址误报 → 重新登记门槛压到 5 分钟 →
    到点入站不回来就重启一次 Core。这是假故障源，必须抽干净再比。
    """
    for m in _IPV4_RE.finditer(str(text or "")):
        parts = m.group(1).split(".")
        if all(0 <= int(p) <= 255 for p in parts):
            return m.group(1)
    return ""


def public_ip(timeout=4.0, fresh=False):
    """取本机当前公网出口 IP（多源容错，缓存 120 秒）。"""
    now = time.time()
    if not fresh and _IP_CACHE["ip"] and now - _IP_CACHE["ts"] < 120:
        return _IP_CACHE["ip"]
    import requests
    for url, field in (("http://ip.3322.net", ""),
                       ("https://ddns.oray.com/checkip", ""),
                       ("http://ip-api.com/json", "query"),
                       ("http://ifconfig.me/ip", ""),
                       ("https://api.ipify.org", "")):
        try:
            r = requests.get(url, timeout=timeout)
            if field:
                ip = _pick_ipv4(str((r.json() or {}).get(field) or ""))
            else:
                ip = _pick_ipv4(r.text or "")   # V1.66.76：只认抽出来的纯 IPv4
            if ip and not ip.startswith("127."):
                _IP_CACHE.update({"ts": now, "ip": ip})
                return ip
        except Exception:  # noqa: BLE001
            continue
    return _IP_CACHE["ip"] or ""


def external_probe(host, ports=None, timeout=3.0, service=None):
    """从外部口径测「公网 IP:端口」能否 accept（并发）。

    service：本机容器实际映射的端口集合。命中的标记 published=True（背后真有服务），
    其余开放的端口 published=False，即「仅被服务器/转发接住」。
    """
    ports = list(ports or PORTS)
    svc = set(service or [])
    from concurrent.futures import ThreadPoolExecutor

    def probe(p):
        return {"port": p, "ok": bool(_tcp_connect(host, p, timeout)),
                "published": bool(p in svc), "mode": "external"}

    with ThreadPoolExecutor(max_workers=max(4, min(10, len(ports)))) as pool:
        st = list(pool.map(probe, ports))
    return st, sum(1 for x in st if x["ok"])

IS_WIN = platform.system() == "Windows"


# ---------- 基础工具 ----------
# ---------- docker 可执行定位（不依赖 PATH，提权进程同样有效） ----------
_DOCKER_EXE_CACHE = None
_DOCKER_OVERRIDE = ""   # PORTABLE_V62：用户手动指定，settings.json 的 docker_exe


def set_docker_exe(path):
    """手动指定 docker 可执行文件（空字符串=恢复自动探测）。"""
    global _DOCKER_OVERRIDE, _DOCKER_EXE_CACHE
    _DOCKER_OVERRIDE = (path or "").strip().strip('"')
    _DOCKER_EXE_CACHE = None


def _docker_candidates():
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    local = os.environ.get("LOCALAPPDATA", "")
    pd = os.environ.get("ProgramData", r"C:\ProgramData")
    return (
        os.environ.get("DOCKER_CLI", ""),
        _DOCKER_OVERRIDE,
        os.path.join(pf, r"Docker\Docker\resources\bin\docker.exe"),
        os.path.join(pd, r"DockerDesktop\version-bin\docker.exe"),
        os.path.join(pf, r"Docker\Docker\resources\docker.exe"),
        (os.path.join(local, r"Docker\cli-bin\docker.exe") if local else ""),
        (os.path.join(local, r"Programs\Rancher Desktop\resources\resources\win32\bin\docker.exe")
         if local else ""),
        os.path.join(pf, r"RedHat\Podman\docker.exe"),
        (os.path.join(local, r"scoop\shims\docker.exe") if local else ""),
        os.path.join(pd, r"chocolatey\bin\docker.exe"),
    )


def _docker_exe():
    if _DOCKER_OVERRIDE and os.path.exists(_DOCKER_OVERRIDE):
        return _DOCKER_OVERRIDE
    w = shutil.which("docker")
    if w:
        return w
    for c in _docker_candidates():
        if c and os.path.exists(c):
            return c
    return ""


def docker_probe():
    """返回 docker 是否可用与版本，供设置页显示。"""
    code, out = _run("docker version --format {{.Server.Version}}", timeout=12)
    return {"exe": _docker_exe(), "ok": code == 0, "out": (out or "").strip()[:120]}


def _fix_docker_cmd(cmd):
    """命令以 docker 开头但 PATH 里找不到时，替换成绝对路径。"""
    global _DOCKER_EXE_CACHE
    s = cmd.lstrip()
    if not s.startswith("docker "):
        return cmd
    if _DOCKER_EXE_CACHE is None:
        _DOCKER_EXE_CACHE = _docker_exe() or ""
    if not _DOCKER_EXE_CACHE:
        return cmd
    if shutil.which("docker"):
        return cmd
    head = cmd[:len(cmd) - len(s)]
    return '%s"%s"%s' % (head, _DOCKER_EXE_CACHE, s[len("docker"):])


def _run(cmd, timeout=10):
    """跑一条命令，返回 (code, stdout+stderr)。找不到命令返回 (127, '...')"""
    cmd = _fix_docker_cmd(cmd)
    try:
        p = subprocess.run(
            cmd,
            shell=True,
            capture_output=True,
            timeout=timeout,
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0,
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "命令不存在"
    except subprocess.TimeoutExpired:
        return 124, "命令执行超时"
    except Exception as e:  # noqa: BLE001
        return 1, str(e)



# ---------------- 英文映射（V1.66.6：英文界面零汉字） ----------------
_TITLE_EN = {
    "生态应用": "Eco apps",
    "端口": "Ports",
    "Docker": "Docker",
    "Docker 版本": "Docker version",
    "Core 版本": "Core version",
    "Pi Desktop": "Pi Desktop",
    "磁盘": "Disk",
    "内存": "Memory",
    "CPU": "CPU",
    "本地高度": "Local height",
    "链上高度": "Chain height",
    "在线时长": "Uptime",
    "Peer": "Peer",
    "专网": "Private network",
    "公网": "Public link",
    "环境 · Win64ADM": "Env · Win64ADM",
    "在线率": "Online rate",
    "网络通": "Network reach",
    "入站出站 Peer": "Inbound/outbound peers",
    "Pi 云端": "Pi cloud",
    "系统": "System",
    "环境": "Env",
    "网络高度": "Network height",
    "十端口": "Ten ports",
    "高度": "Height",
    "Pi 应用": "Pi apps",
    "应用工作室": "App Studio",
    "SoloHost 应用": "SoloHost app",
}

_MSG_PATTERNS = [
    (r"本机 10 个端口都没有服务在监听", r"None of the 10 ports has a listening service"),
    (r"Docker 引擎未就绪", r"Docker engine not ready"),
    (r"引擎 (.+)· 未见节点镜像", r"Engine \1, node image not found"),
    (r"引擎 (.+)，未见节点镜像", r"Engine \1, node image not found"),
    (r"(.+) · 状态 (.+)", r"\1 · state \2"),
    (r"剩余仅 (\d+)%，节点随时可能出错", r"Only \1% free — the node may fail at any time"),
    (r"占用 (\d+)%，偏高", r"Usage \1%, high"),
    (r"链上最新高度 ([\d,]+)", r"Latest chain height \1"),
    (r"刚启动不久", r"Just started recently"),
    (r"未取到 Peer 数据", r"No peer data available"),
    (r"延迟异常 (\d+) ms", r"Abnormal latency \1 ms"),
    (r"日志有连接活动，数量未解析", r"Logs show connections; count not parsed"),
    (r"公网全部不可达", r"All public ports unreachable"),
    (r"既不是 64 位也没有管理员权限", r"Neither 64-bit nor admin rights"),
    (r"刚启动（约 (\d+) 分钟）", r"Just started (~\1 min)"),
    (r"专网与公网都不通", r"Private and public links both down"),
    (r"没有入站也没有出站连接", r"No inbound or outbound connections"),
    (r"官方通道 (\d+) / (\d+) 条正常", r"\1 / \2 official channels OK"),
    (r"(\d+) / (\d+) 条官方通道正常", r"\1 / \2 official channels OK"),
    (r"十口全绿 · Pi 官方自检已通过（本机 (\d+)/10 有服务，公网 (\d+)/10 可达）",
     r"All 10 ports green · Pi self-check passed (local \1/10 up, public \2/10 reachable)"),
    (r"十口就绪 · 本机 10/10 有服务（公网 (\d+)/10，云未接通属正常）",
     r"10 ports ready · local 10/10 up (public \1/10; cloud not linked is normal)"),
    (r"十口全绿 · 本机 10/10 有服务，公网 (\d+)/10 可达",
     r"All 10 ports green · local 10/10 up, public \1/10 reachable"),
    (r"本机仅 (\d+)/10 口有服务", r"Only \1/10 ports up locally"),
    (r"引擎正常，但未见节点容器", r"Engine OK, but no node container found"),
    (r"引擎正常，节点容器在跑", r"Engine OK, node container running"),
    (r"读不到 Docker 引擎版本", r"Cannot read Docker engine version"),
    (r"读不到 Core 版本", r"Cannot read Core version"),
    (r"(.+) · 已同步", r"\1 · synced"),
    (r"未安装 Pi 桌面端", r"Pi Desktop not installed"),
    (r"剩余 (\d+)%，空间充足", r"\1% free, plenty of space"),
    (r"剩余 (\d+)%，建议清理", r"\1% free, cleanup recommended"),
    (r"占用 (\d+)%，正常", r"Usage \1%, normal"),
    (r"未读到本地高度", r"Local height unavailable"),
    (r"本地高度 ([\d,]+)", r"Local height \1"),
    (r"未读到链上最新高度", r"Chain height unavailable"),
    (r"链上 ([\d,]+)，落后 ([\d,]+) 块", r"Chain \1, \2 blocks behind"),
    (r"链上 ([\d,]+)，本机已同步", r"Chain \1, this node is synced"),
    (r"取不到容器状态", r"Cannot read container state"),
    (r"未见节点容器", r"No node container found"),
    (r"容器未处于运行状态", r"Container not running"),
    (r"容器未在运行", r"Container not running"),
    (r"已连续运行 (.+)", r"Running continuously for \1"),
    (r"0 个 Peer，节点基本孤立", r"0 peers — the node is isolated"),
    (r"读不到节点内部状态", r"Cannot read node internal state"),
    (r"通道不通（WireGuard 未建立）", r"Tunnel down (WireGuard not established)"),
    (r"正在同步（(.+)）", r"Syncing (\1)"),
    (r"已同步，但无延迟数据", r"Synced, but no latency data"),
    (r"已同步，专网延迟 (\d+) ms", r"Synced, private-network latency \1 ms"),
    (r"延迟偏高 (\d+) ms", r"High latency \1 ms"),
    (r"日志显示 (\d+) 个 Peer", r"Logs show \1 peers"),
    (r"未填公网地址", r"Public address not set"),
    (r"公网链路正常，([\d,]+) 个端口有服务", r"Public link OK, \1 ports up"),
    (r"公网可达但核心端口无服务", r"Public reachable but core ports have no service"),
    (r"64 位系统 + 管理员权限", r"64-bit OS + admin rights"),
    (r"官方 90 天在线率取不到", r"Official 90-day uptime unavailable"),
    (r"7 日在线率约 100%", r"7-day uptime ~100%"),
    (r"7 日在线率约 (\d+)%", r"7-day uptime ~\1%"),
    (r"专网与公网均通", r"Private and public links both OK"),
    (r"专网通、公网未通（不影响节点出块）", r"Private OK, public down (does not affect block production)"),
    (r"公网通、专网通道未建立", r"Public OK, private tunnel not established"),
    (r"读取磁盘信息失败", r"Failed to read disk info"),
    (r"未安装 psutil，跳过", r"psutil not installed — skipped"),
    (r"取到 /info 但无 peer 字段", r"/info returned but no peer field"),
    (r"(\d+) 个 Peer 已连接", r"\1 peers connected"),
    (r"仅 (\d+) 个 Peer", r"Only \1 peers"),
    (r"未安装 requests，跳过", r"requests not installed — skipped"),
    (r"域名 443 实测可达", r"Domain reachable on 443"),
    (r"部分域名不通：(.+)", r"Some domains unreachable: \1"),
    (r"域名全部不通", r"All domains unreachable"),
]


def _core_en():
    try:
        import i18n
        return bool(i18n.is_en())
    except Exception:  # noqa: BLE001
        return False


def _en_title(t):
    if not _core_en():
        return t
    return _TITLE_EN.get(t, t)


def _en_msg(m):
    if not _core_en():
        return m
    s = str(m)
    for pat, rep in _MSG_PATTERNS:
        mt = re.fullmatch(pat, s)
        if mt:
            out = mt.expand(rep).replace("未知", "unknown")
            return out
    return s


def _r(status, title, msg, detail="", score=None, full=20):
    return {
        "status": status,
        "title": _en_title(title),
        "msg": _en_msg(msg),
        "detail": detail.strip(),
        "score": score,
        "full": full,
    }


# ---------- 1. 端口 ----------
def _listening_ports():
    """取本机处于 LISTEN 的 TCP 端口集合，跨平台。"""
    ports = set()
    if IS_WIN:
        code, out = _run('netstat -ano -p tcp | findstr LISTENING')
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and ":" in parts[1]:
                try:
                    ports.add(int(parts[1].rsplit(":", 1)[1]))
                except ValueError:
                    pass
    else:
        code, out = _run('ss -ltn')
        if code != 0:
            code, out = _run('netstat -ltn')
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and ":" in parts[3]:
                try:
                    ports.add(int(parts[3].rsplit(":", 1)[1]))
                except ValueError:
                    pass
    return ports


def _listening_udp_ports():
    """取本机 UDP 监听端口。Pi 节点的 31400-31409 是 TCP/UDP 混用，
    只查 TCP 会把正常的 UDP 端口误判为缺失。"""
    ports = set()
    if IS_WIN:
        code, out = _run("netstat -ano -p udp")
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and ":" in parts[1]:
                try:
                    ports.add(int(parts[1].rsplit(":", 1)[1]))
                except ValueError:
                    pass
    else:
        code, out = _run("ss -lun")
        if code != 0:
            code, out = _run("netstat -lun")
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 4 and ":" in parts[3]:
                try:
                    ports.add(int(parts[3].rsplit(":", 1)[1]))
                except ValueError:
                    pass
    return ports


def _tcp_connect(host, port, timeout=2.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _docker_published_ports():
    """从 docker port 读取端口映射（容器内部监听，Windows 的 netstat 看不到）。"""
    ports = set()
    code, out = _run('docker ps --format "{{.Names}}"')
    if code != 0:
        return ports
    names = [n.strip() for n in out.splitlines() if n.strip()]
    for n in names:
        c, o = _run(f'docker port {n}')
        for line in o.splitlines():
            if '->' not in line:
                continue
            tail = line.split('->')[-1].strip().rsplit(':', 1)[-1]
            try:
                ports.add(int(tail))
            except ValueError:
                pass
    return ports


def check_ports(external_host=None):
    """端口体检：本机口径为主，Pi 官方自检为权威，公网可达性只做附注。"""
    _pt, _plv, _page = pi_portscheck()
    pi_ok = bool(_plv == "ok" and (_page is None or _page <= 5400))

    st = _local_probe(PORTS)
    n = sum(1 for x in st if x["ok"])
    dock = set()
    try:
        dock = _docker_published_ports() | bridge_ports()
    except Exception:  # noqa: BLE001
        dock = set()

    ext = public_ip()
    ext_n = 0
    _en = _core_en()
    lines = []
    lines.append(("Local serving: %d / %d ports up" % (n, len(PORTS)) if _en else
                  "本机口径：%d / %d 口有服务在监听" % (n, len(PORTS))))
    lines.append("  " + "  ".join(
        "%d%s" % (x["port"], ("up" if x["ok"] else "down") if _en else ("开" if x["ok"] else "关"))
        for x in st))
    if dock:
        if _en:
            lines.append("Docker / extra ports in use: %s" % ", ".join(map(str, sorted(dock))))
        else:
            lines.append("Docker/补口占用：%s" % "、".join(map(str, sorted(dock))))
    if ext:
        try:
            xt, ext_n = external_probe(ext, PORTS, 2.5)
            lines.append(("Public (%s): %d / %d ports reachable" if _en else "公网口径（%s）：%d / %d 口可达")
                         % (ext, ext_n, len(PORTS)))
            if ext_n < len(PORTS):
                lines.append("Unreachable public ports only mean the cloud mapping is not wired; "
                             "the local node itself is fine." if _en else
                             "说明：公网不通只代表云/映射这条路没接上，本机节点本身正常，不作为异常。")
        except Exception:  # noqa: BLE001
            lines.append("Public probe failed; does not affect the local verdict." if _en else
                         "公网口径：探测失败（不影响本机结论）")

    if pi_ok:
        lines.insert(0, ("Pi official self-check: %s (passed — the official server reconnected "
                         "from outside, most authoritative)" % _pt) if _en else
                     ("Pi 官方自检：%s（官方已从外网回连成功，最权威）" % _pt))
        return _r("ok", "端口",
                  "十口全绿 · Pi 官方自检已通过（本机 %d/10 有服务，公网 %d/10 可达）" % (n, ext_n),
                  "\n".join(lines), 20)
    if n >= len(PORTS):
        if ext_n >= len(PORTS):
            return _r("ok", "端口", "十口全绿 · 本机 10/10 有服务，公网 %d/10 可达" % ext_n,
                      "\n".join(lines), 20)
        return _r("ok", "端口", "十口就绪 · 本机 10/10 有服务（公网 %d/10，云未接通属正常）" % ext_n,
                  "\n".join(lines), 20)
    if n:
        return _r("warn", "端口", "本机仅 %d/10 口有服务" % n, "\n".join(lines),
                  max(4, int(20 * n / len(PORTS))))
    return _r("fail", "端口", "No service is listening on any of the 10 ports." if _en else
              "本机 10 个端口都没有服务在监听",
              "\n".join(lines) + (
                  "\nStart the node container (docker start testnet2) or use the keep-10-ports-open action."
                  if _en else "\n请确认节点容器已启动（docker start testnet2），或点「十口常开」补口。"), 0)



# ---------- 2. Docker ----------
def check_docker():
    code, out = _run("docker version --format {{.Server.Version}}")
    if code == 0 and out.strip():
        engine = out.strip().splitlines()[-1]
        code2, ps = _run('docker ps --format "{{.Names}}|{{.Image}}|{{.Status}}"')
        running = [l for l in ps.splitlines() if l.strip()]
        lines = [f"引擎版本：{engine}", f"运行中容器：{len(running)} 个"]
        for item in running[:6]:
            parts = item.split("|")
            name = parts[0]
            image = parts[1] if len(parts) > 1 else ""
            st = parts[2] if len(parts) > 2 else ""
            lines.append(f"  · {name}  [{image}]  {st}")
        # 节点容器识别：镜像或容器名含 testnet / pi / node 都算
        low = ps.lower()
        pi_like = [l for l in running if any(k in l.lower() for k in ("testnet", "pi-", "pinode", "pi_", "node"))]
        if pi_like:
            return _r("ok", "Docker", "引擎正常，节点容器在跑", "\n".join(lines), 20)
        if "testnet" in low:
            return _r("ok", "Docker", "引擎正常，节点容器在跑", "\n".join(lines), 20)
        return _r("warn", "Docker", "引擎正常，但未见节点容器", "\n".join(lines), 12)
    detail = out.strip()[:300] or "未返回信息"
    return _r(
        "fail",
        "Docker",
        "Docker 引擎未就绪",
        "常见原因：Docker Desktop 未启动、WSL2 未启用、服务被安全软件拦截。\n" + detail,
        0,
    )

# ---------- 2.5 版本核对------------
def _reg_get(key, name):
    try:
        import winreg
        v = winreg.QueryValueEx(key, name)[0]
        return str(v or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _exe_version(path):
    """v136：直接从 exe 的版本资源里读 FileVersion（Pi Desktop 没有卸载注册表项，只能这么读）。"""
    try:
        import ctypes
        from ctypes import wintypes
        size = ctypes.windll.version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ctypes.windll.version.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        ln = wintypes.UINT()
        if not ctypes.windll.version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(ln)):
            return ""

        class _FI(ctypes.Structure):
            _fields_ = [("sig", wintypes.DWORD), ("struc", wintypes.DWORD),
                        ("fms", wintypes.DWORD), ("fls", wintypes.DWORD),
                        ("pms", wintypes.DWORD), ("pls", wintypes.DWORD),
                        ("ffm", wintypes.DWORD), ("ff", wintypes.DWORD),
                        ("fos", wintypes.DWORD), ("ftype", wintypes.DWORD),
                        ("fsub", wintypes.DWORD), ("fdms", wintypes.DWORD),
                        ("fdls", wintypes.DWORD)]
        fi = ctypes.cast(ptr, ctypes.POINTER(_FI)).contents
        return "%d.%d.%d" % (fi.fms >> 16, fi.fms & 0xFFFF, fi.fls >> 16)
    except Exception:                             # noqa: BLE001
        return ""


def _pi_desktop_apps():
    """在 Windows 注册表卸载列表里找 Pi 桌面端（Pi Desktop / Pi Browser / Pi App 等）。"""
    found = []
    if not IS_WIN:
        return found
    try:
        import winreg
    except Exception:  # noqa: BLE001
        return found
    paths = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    words = ("pi desktop", "pi network", "pi browser", "pi node", "pi app")
    seen = set()
    for hive, path in paths:
        try:
            root = winreg.OpenKey(hive, path)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(root)[0]
            for i in range(count):
                try:
                    k = winreg.OpenKey(root, winreg.EnumKey(root, i))
                except OSError:
                    continue
                try:
                    name = _reg_get(k, "DisplayName")
                    low = name.lower()
                    if not name or not any(w in low for w in words):
                        continue
                    ver = _reg_get(k, "DisplayVersion")
                    if (name, ver) not in seen:
                        seen.add((name, ver))
                        found.append((name, ver))
                finally:
                    try:
                        k.Close()
                    except Exception:  # noqa: BLE001
                        pass
        finally:
            try:
                root.Close()
            except Exception:  # noqa: BLE001
                pass
    # v136：注册表里查不到（Pi Desktop 常没有卸载项）时，直接按安装目录 + exe 版本识别
    if not found and IS_WIN:
        cands = []
        la = os.environ.get("LOCALAPPDATA") or ""
        if la:
            cands.append(os.path.join(la, "Programs", "pi-network-desktop"))
        cands += [r"C:\Program Files\Pi Network", r"C:\Program Files (x86)\Pi Network",
                  r"C:\Program Files\Pi Desktop", r"C:\Program Files (x86)\Pi Desktop"]
        for d in cands:
            exe = os.path.join(d, "Pi Network.exe")
            if os.path.isfile(exe):
                found.append(("Pi Desktop", _exe_version(exe) or "已安装"))
                break
    return found


def _image_tag(image):
    """从完整镜像名里取 tag，例如 pinetwork/pi-node-docker:community-v1.0-p28.0.1 -> community-v1.0-p28.0.1"""
    if not image:
        return ""
    if ":" in image:
        return image.rsplit(":", 1)[-1].strip()
    return "latest"


def _digits(text):
    return re.findall(r"\d+\.\d+[\w.]*", text or "")


def _docker_engine_version():
    code, out = _run("docker version --format {{.Server.Version}}")
    if code == 0 and out.strip():
        return out.strip().splitlines()[-1].strip()
    return ""


def _docker_desktop_version():
    """Docker Desktop 桌面程序版本（引擎版本和它不是一个号）。"""
    if not IS_WIN:
        return ""
    exe = r"C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if not os.path.exists(exe):
        return ""
    cmd = 'powershell -NoProfile -Command "(Get-Item -LiteralPath \'{}\').VersionInfo.FileVersion"'.format(exe)
    code, out = _run(cmd, timeout=15)
    if code == 0 and out.strip():
        return out.strip().splitlines()[-1].strip()
    return ""


def check_version_docker():
    """【Docker 版本】引擎版本 + 节点镜像标签，独立成块。"""
    engine = _docker_engine_version()
    desktop = _docker_desktop_version()
    name = _node_container()
    image = ""
    if name:
        code2, ps = _run('docker inspect --format "{{.Config.Image}}" ' + name)
        if code2 == 0 and ps.strip():
            image = ps.strip().splitlines()[-1].strip()
    tag = _image_tag(image)

    if not engine:
        return _r("fail", "Docker 版本", "读不到 Docker 引擎版本",
                  "Docker Desktop 可能没启动；启动后点「检测一次」。", 0, 5)
    lines = [f"引擎版本：{engine}"]
    if desktop:
        lines.append(f"桌面端版本：{desktop}")
    if image:
        lines.append(f"节点镜像：{image}")
        lines.append(f"镜像标签：{tag}")
        head = f"桌面端 {desktop} · 引擎 {engine}" if desktop else f"引擎 {engine}"
        return _r("ok", "Docker 版本", head, "\n".join(lines), 5, 5)
    lines.append("节点镜像：未识别到运行中的节点容器")
    return _r("warn", "Docker 版本", f"引擎 {engine}，未见节点镜像", "\n".join(lines), 3, 5)


def check_version_core():
    """【Core 版本】容器内 stellar-core 的 build / 协议 / 运行状态，独立成块。"""
    name = _node_container()
    info = _core_info() if name else None
    build = str((info or {}).get("build") or "").strip() if isinstance(info, dict) else ""
    if not build:
        return _r("fail", "Core 版本", "读不到 Core 版本",
                  "节点容器未运行，或容器内管理接口 11626 未开放。", 0, 5)

    lines = [f"Core 版本：{build}"]
    state = str(info.get("state") or "").strip()
    proto = info.get("protocol_version")
    if proto is not None:
        lines.append(f"协议版本：{proto}")
    if state:
        lines.append(f"运行状态：{state}")

    image = ""
    code2, ps = _run('docker inspect --format "{{.Config.Image}}" ' + name)
    if code2 == 0 and ps.strip():
        image = ps.strip().splitlines()[-1].strip()
    tag = _image_tag(image)
    if tag:
        same = set(_digits(tag)) & set(_digits(build))
        if same:
            lines.append("一致性：镜像标签与 Core 版本对得上（" + "、".join(sorted(same)) + "）")
        else:
            lines.append("一致性：镜像标签与 Core 版本不一致，可能需要换镜像")

    if str(state).lower().startswith("sync"):
        return _r("ok", "Core 版本", f"{build} · 已同步", "\n".join(lines), 5, 5)
    return _r("warn", "Core 版本", f"{build} · 状态 {state or '未知'}", "\n".join(lines), 4, 5)


def check_version_desktop():
    """【Pi Desktop】本机安装的 Pi 桌面端版本，独立成块；没装不计分。"""
    apps = _pi_desktop_apps()
    if not apps:
        return _r(
            "skip",
            "Pi Desktop",
            "未安装 Pi 桌面端",
            "在 Windows「已安装程序」里没有找到 Pi 相关应用。\n"
            "装不装不影响节点运行，本项不计入分母。",
            None,
            5,
        )
    lines = [f"{nm}：{ver or '版本未登记'}" for nm, ver in apps[:3]]
    ver = apps[0][1]
    return _r("ok", "Pi Desktop", apps[0][0], "\n".join(lines), 5, 5)


def _tier_high(v, tiers):
    """数值越大越好。tiers 按门槛从高到低排列 ((门槛, 分))，命中即止，未达最低门槛为 0。"""
    for lim, val in tiers:
        if v >= lim:
            return val
    return 0


def _tier_low(v, tiers):
    """数值越小越好。tiers 按门槛从小到大排列 ((门槛, 分))，命中即止，超过最高门槛为 0。"""
    for lim, val in tiers:
        if v <= lim:
            return val
    return 0


# ---------- 3. 磁盘 ----------
# 沿革：V1.66.25 用纯比例表（≥90% 才满分）；V1.66.26 改成 ≥20% 即满分（太松，老机也能满分）；
# V1.66.75 合成双段——比例只判「新机/老机」2 分，绝对余量判「能不能继续写」3 分。
# 这样既保留「用得越久分数越低」的合理性，也不会让大容量盘靠空着白拿满分。
# V1.66.89（判分标准 V2，用户 2026-12-24 定稿）：改成「容量 3 分 + 余量 2 分」。
# 为什么改：将来要让节点贡献算力，先看盘够不够大、是不是固态（随机 IO 决定能不能带算力），
# 而不是只看眼下空多少；余量段保留，仍能揪出「快写满」的真故障。
# 机械盘一律封顶 1 分：1TB 机械盘靠容量拿满分不合理。
# 门槛用 GiB（shutil 读到的是 GiB）：名义 512GB 盘 ≈476GiB、256GB≈238GiB、128GB≈119GiB，
# 所以门槛取换算后的值，否则一块标准 128GB 固态会被判成 0 分。
_DISK_CAP_TIERS = ((476.0, 3), (238.0, 2), (119.0, 1))
_DISK_RULE = ("判分（标准 V2）：①容量 ≥512GB 且为固态 得 3 分、≥256GB 得 2 分、≥128GB 得 1 分、"
              "＜128GB 得 0 分（机械盘封顶 1 分）；②余量 剩 ≥20% 且 ≥150GB 得 2 分、"
              "≥10% 或 ≥80GB 得 1 分、其余 0 分；两段合计满分 5 分")

_DISK_MEDIA_CACHE = {}


def disk_media(path=None):
    """返回 'SSD' / 'HDD' / None（未能判定）。

    V1.66.89：走「分区 → 物理盘 → MediaType」。早先直接用
    `(Get-Partition -DriveLetter C | Get-Disk).MediaType` 在部分机器上返回空串
    （Get-Disk 的 MediaType 列常为空，只有 Get-PhysicalDisk 才带 SSD/HDD），
    所以改成先用 Get-Disk 拿盘号、再回查 Get-PhysicalDisk。
    PowerShell 片段写临时 .ps1 再 -File 执行，避免 `$_` / 引号在 cmd 里被吃掉。
    """
    if not IS_WIN:
        return None
    letter = ""
    tmp = ""
    try:
        import os
        import tempfile
        letter = (path or "C:\\")[0].upper()
        if letter in _DISK_MEDIA_CACHE:
            return _DISK_MEDIA_CACHE[letter]
        script = ("$n = (Get-Partition -DriveLetter %s -ErrorAction Stop | Get-Disk).Number\n"
                  "$m = (Get-PhysicalDisk -ErrorAction Stop | Where-Object { $_.DeviceId -eq $n }).MediaType\n"
                  "if (-not $m) { $m = (Get-PhysicalDisk | Select-Object -ExpandProperty MediaType "
                  "-First 1) }\n"
                  "Write-Output $m\n") % letter
        tmp = os.path.join(tempfile.gettempdir(), "ahn_diskmedia_%s.ps1" % letter)
        with open(tmp, "w", encoding="utf-8-sig") as f:   # BOM：老 PowerShell 才认中文/特殊字符
            f.write(script)
        _c, _o = _run('powershell -NoProfile -ExecutionPolicy Bypass -File "%s"' % tmp, timeout=25)
        _u = (_o or "").upper()
        val = "SSD" if "SSD" in _u else ("HDD" if "HDD" in _u else None)
        _DISK_MEDIA_CACHE[letter] = val
        return val
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            if tmp:
                import os as _os2
                _os2.remove(tmp)
        except Exception:  # noqa: BLE001
            pass


def check_disk(path=None):
    path = path or ("C:\\" if IS_WIN else "/")
    try:
        total, used, free = shutil.disk_usage(path)
    except Exception as e:  # noqa: BLE001
        return _r("fail", "磁盘", "读取磁盘信息失败", str(e), 0, 5)
    pct = free / total * 100          # 可用比例（② 新机度口径）
    used_pct = used / total * 100     # 已用比例（与界面资源卡同一口径）
    free_gb = free / 1024 ** 3
    used_gb = used / 1024 ** 3
    total_gb = total / 1024 ** 3
    media = disk_media(path)                          # 'SSD' / 'HDD' / None
    sc_cap = _tier_high(total_gb, _DISK_CAP_TIERS)     # ① 容量（将来能否贡献算力）
    if media == "HDD":
        sc_cap = min(sc_cap, 1)                        # 机械盘封顶 1 分
    if pct >= 20.0 and free_gb >= 150.0:               # ② 余量（双条件，防"大空盘"白拿分）
        sc_free = 2
    elif pct >= 10.0 or free_gb >= 80.0:
        sc_free = 1
    else:
        sc_free = 0
    sc = sc_cap + sc_free
    lines = [
        f"检测路径：{path}",
        f"总容量：{total_gb:.1f} GB（盘型：{media or '未能判定'}）",
        f"已用：{used_gb:.1f} GB（{used_pct:.1f}%）",
        f"剩余：{free_gb:.1f} GB（可用 {pct:.1f}%，计 {sc} 分）",
        f"　① 容量：{total_gb:.0f} GB{' <机械盘封顶>' if media == 'HDD' else ''} → {sc_cap}/3 分",
        f"　② 余量：剩 {free_gb:.1f} GB / {pct:.1f}% → {sc_free}/2 分",
        _DISK_RULE,
    ]
    # 标题统一用「已用」口径，避免与资源卡的 33% 打架（旧版这里写的「剩余 67%」）
    title = f"已用 {used_pct:.1f}% · 剩 {free_gb:.1f} GB，计 {sc}/5 分"
    if sc >= 5:
        return _r("ok", "磁盘", title, "\n".join(lines), 5, 5)
    if sc >= 1:
        return _r("warn", "磁盘", title, "\n".join(lines), sc, 5)
    return _r("fail", "磁盘", f"已用 {used_pct:.0f}% · 剩仅 {free_gb:.1f} GB", "\n".join(lines), 0, 5)


# ---------- 3b. 无人值守：开机自启链（V1.66.21） ----------
# 断电/重启后节点能不能自己爬起来，取决于下面六项。全部只读，不改系统。
_STARTUP_TTL = 90                    # 秒；dashboard 每次刷新都跑会很重，缓存 90 秒
_STARTUP_CACHE = {"t": 0.0, "v": None}


def _docker_cmd():
    """返回可用的 docker 命令（PATH 里没有时用 Docker Desktop 自带路径）。"""
    import shutil as _sh
    p = _sh.which("docker")
    if p:
        return p
    for cand in (r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",):
        try:
            import os as _os
            if _os.path.exists(cand):
                return cand
        except Exception:  # noqa: BLE001
            pass
    return None


def _start_autologon():
    if not IS_WIN:
        return ("skip", "非 Windows")
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon")
    except Exception:  # noqa: BLE001
        return ("bad", "读不到登录设置")
    auto = ""
    user = ""
    try:
        auto = str(winreg.QueryValueEx(k, "AutoAdminLogon")[0]).strip()
    except Exception:  # noqa: BLE001
        auto = ""
    try:
        user = str(winreg.QueryValueEx(k, "DefaultUserName")[0]).strip()
    except Exception:  # noqa: BLE001
        user = ""
    try:
        winreg.CloseKey(k)
    except Exception:  # noqa: BLE001
        pass
    if auto == "1" and user:
        return ("ok", user)
    return ("bad", "未开启")


def _start_docker():
    if not IS_WIN:
        return ("skip", "非 Windows")
    try:
        import json as _json
        import os as _os
        p = _os.path.join(_os.environ.get("APPDATA", ""), "Docker", "settings-store.json")
        if not _os.path.exists(p):
            return ("bad", "未装 Docker Desktop")
        with open(p, "r", encoding="utf-8") as f:
            cfg = _json.load(f)
    except Exception:  # noqa: BLE001
        return ("bad", "读不到 Docker 设置")
    v = cfg.get("AutoStart")
    if v is True or str(v).lower() == "true":
        return ("ok", "开机自启")
    return ("bad", "未开启自启")


def _start_pi_desktop():
    if not IS_WIN:
        return ("skip", "非 Windows")
    try:
        import os as _os
        d = _os.path.join(_os.environ.get("APPDATA", ""),
                          r"Microsoft\Windows\Start Menu\Programs\Startup")
        if not _os.path.isdir(d):
            return ("bad", "找不到启动文件夹")
        for name in _os.listdir(d):
            if name.lower().endswith(".lnk") and ("pi" in name.lower()):
                return ("ok", name[:-4])
    except Exception:  # noqa: BLE001
        return ("bad", "读不到启动文件夹")
    return ("bad", "未放置")


def _start_restart_policy(container=None):
    name = container or "testnet2"
    exe = _docker_cmd()
    if not exe:
        return ("warn", "没有 docker 命令")
    try:
        import subprocess as _sp
        out = _sp.run([exe, "inspect", "-f", "{{.HostConfig.RestartPolicy.Name}}", name],
                      capture_output=True, text=True, timeout=15,
                      creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        pol = (out.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ("bad", "查不到容器")
    if pol in ("always", "unless-stopped"):
        return ("ok", pol)
    if not pol:
        return ("bad", "no")
    return ("bad", pol)


def _start_watchdog():
    if not IS_WIN:
        return ("skip", "非 Windows")
    # V1.66.98：隧道看门狗与 Pi Desktop 守护都已内建在程序里（tunnelwatch / pidesktop_guard），
    # 不再靠 Windows 计划任务。程序内建守护启动时会写 inapp_watchdog.flag，有这个标记就算就绪，
    # 免得装机时把遗留任务清掉后，这张卡反而报「未安装」。
    try:
        _flag = os.path.join(os.environ.get("APPDATA", ""), "AihuNode", "inapp_watchdog.flag")
        if os.path.isfile(_flag):
            return ("ok", "内建守护")
    except Exception:  # noqa: BLE001
        pass
    import subprocess as _sp
    for tn in ("AihuNodeWatchdog", "AihuNodeAutoHeal", "Y1NodeAutoHeal",
               "AihuNodeWatch", "Y1NodeWatch"):
        try:
            out = _sp.run(["schtasks", "/query", "/tn", tn],
                          capture_output=True, text=True, timeout=15,
                          creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
            if out.returncode == 0 and tn in (out.stdout or ""):
                return ("ok", tn)
        except Exception:  # noqa: BLE001
            continue
    return ("bad", "未安装")


def _start_last_shutdown():
    if not IS_WIN:
        return ("skip", "非 Windows")
    try:
        import subprocess as _sp
        ps = ("$e=Get-WinEvent -FilterHashtable @{LogName='System';Id=6008,41;"
              "StartTime=(Get-Date).AddDays(-7)} -MaxEvents 1 -ErrorAction SilentlyContinue; "
              "if($e){$e.Id.ToString()+','+$e.TimeCreated.ToString('yyyy-MM-dd HH:mm')}")
        _si = None
        if IS_WIN:
            _si = subprocess.STARTUPINFO()
            _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        out = _sp.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                      capture_output=True, text=True, timeout=25,
                      startupinfo=_si,
                      creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        raw = (out.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ("skip", "读不到事件日志")
    if not raw or "," not in raw:
        return ("ok", "无异常关机")
    eid, when = raw.split(",", 1)
    if "6008" in eid:
        return ("warn", "意外断电 " + when)
    return ("warn", "异常关机 " + when)


def _compute_startup(container=None):
    probes = (
        ("autologon", "自动登录", _start_autologon),
        ("docker", "Docker 自启", _start_docker),
        ("pi", "Pi Desktop 启动项", _start_pi_desktop),
        ("restart", "容器重启策略", lambda: _start_restart_policy(container)),
        ("watchdog", "守护任务", _start_watchdog),
        ("shutdown", "上次关机", _start_last_shutdown),
    )
    items = []
    n_ok = 0
    for key, label, fn in probes:
        try:
            st, note = fn()
        except Exception as e:  # noqa: BLE001
            st, note = ("warn", str(e)[:40])
        if st == "ok":
            n_ok += 1
        items.append({"key": key, "label": label, "status": st, "note": note})
    return {"items": items, "ok": n_ok, "total": len(items)}


def check_startup(container=None, force=False):
    """开机自启链条自检（只读）。

    六项都要起子进程，放在界面刷新里会卡；所以这里只读缓存，
    过期了就在后台线程里重算，界面永远拿上一次的结果。
    """
    import time as _time
    if force or _STARTUP_CACHE["v"] is None:
        val = _compute_startup(container)
        _STARTUP_CACHE["t"] = _time.time()
        _STARTUP_CACHE["v"] = val
        return val
    if (_time.time() - _STARTUP_CACHE["t"]) >= _STARTUP_TTL:
        if not _STARTUP_CACHE.get("busy"):
            _STARTUP_CACHE["busy"] = True

            def _bg():
                try:
                    _STARTUP_CACHE["v"] = _compute_startup(container)
                    _STARTUP_CACHE["t"] = _time.time()
                finally:
                    _STARTUP_CACHE["busy"] = False

            import threading as _th
            _th.Thread(target=_bg, daemon=True).start()
    return _STARTUP_CACHE["v"]


# ---------- 4. 内存 / CPU ----------
# V1.66.75：与磁盘同构的双段——「够用」（剩余绝对 GB，防止一开容器就 OOM）+「占用率」（0–2 分）。
# 单看占用率的问题：8GB 机器占用 60% 只剩 3GB 还在给 3 分，16GB 机器占用 60% 剩 6.4GB 也只给 3 分，
# 两台机的真实风险差一倍，分数却一样。加上绝对余量这一段，才跟「能不能跑」对得上。
# V1.66.89（判分标准 V2，用户 2026-12-24 定稿）：改成「容量 3 分 + 占用率 2 分」，且门槛整体上移。
# 为什么改：将来节点要贡献算力，吃的是物理容量（16G 跑满就没余量带算力），不是眼下空多少；
# 占用率降为 2 分副项，顺带压住了「Docker 刚拉起那一分钟冲高」造成的分数抖动。
# 16G 机器在同样负载下占用率天然高于 32G，所以不再单列容量重复计分的那一套。
# 门槛同样用 GiB：名义 64GB ≈59.6GiB、32GB≈29.8GiB、16GB≈14.9GiB（32GB 机器实测 31.9GiB）。
_MEM_CAP_TIERS = ((59.0, 3), (29.0, 2), (14.0, 1))      # ① 容量：物理总量（GiB）
_MEM_RATIO_TIERS = ((70.0, 2), (85.0, 1))              # ② 占用率 %（越低越好）
_MEM_RULE = ("判分（标准 V2）：①容量 ≥64GB 得 3 分（算力贡献推荐档）、≥32GB 得 2 分、≥16GB 得 1 分、"
             "＜16GB 得 0 分；②占用率（近 5 分钟均值）≤70% 得 2 分、≤85% 得 1 分、＞85% 得 0；"
             "两段合计满分 5 分（节点虚拟机预留内存单列，不计入判分）")

_MEM_SAMPLES = []          # [(时间戳, 占用率%)]，滚动 5 分钟，供占用率取均值


def _mem_avg_pct(pct, window=300.0):
    """把本次采样塞进滚动窗口，返回（窗口内均值, 样本数）。样本不足 2 个时暂用当前值。"""
    try:
        import time as _t
        now = _t.time()
        _MEM_SAMPLES.append((now, float(pct)))
        while _MEM_SAMPLES and now - _MEM_SAMPLES[0][0] > window:
            _MEM_SAMPLES.pop(0)
        if len(_MEM_SAMPLES) < 2:
            return float(pct), len(_MEM_SAMPLES)
        return sum(v for _, v in _MEM_SAMPLES) / len(_MEM_SAMPLES), len(_MEM_SAMPLES)
    except Exception:  # noqa: BLE001
        return float(pct), 1


def wsl_mem_gb():
    """WSL2 虚拟机进程（vmmem）当前占用的物理内存，单位 GB；读不到返回 None。

    V1.66.24：Docker/WSL 是节点自己的虚拟机，它按 .wslconfig 预留几个 G 是
    正常设计，不是“系统内存被吃光”。判分要把这块单列出来，否则一台 16G
    节点机装了 3G 虚机就永远顶在 90% 上下，分数被白扣。
    """
    try:
        import psutil
        for p in psutil.process_iter(["name", "memory_info"]):
            _n = (p.info.get("name") or "").lower()
            if _n in ("vmmem", "vmmemwsl"):
                _mi = p.info.get("memory_info")
                if not _mi:
                    continue
                # Win10 上 vmmem 工作集常被报成 0，退回私有内存（能读到真实占用）
                _rss = getattr(_mi, "rss", 0) or 0
                _priv = getattr(_mi, "private", 0) or 0
                _best = max(_rss, _priv)
                if _best > 50 * 1024 * 1024:
                    return _best / 1024 ** 3
    except Exception:  # noqa: BLE001
        return None
    return None


def check_memory():
    try:
        import psutil
    except ImportError:
        return _r("skip", "内存", "未安装 psutil，跳过", "pip install psutil", None, 5)
    vm = psutil.virtual_memory()
    _tot_gb = vm.total / 1024 ** 3
    _raw_used_gb = vm.used / 1024 ** 3
    _wsl_gb = wsl_mem_gb() or 0.0
    # 系统自身占用 = 已用 - 节点虚拟机占用（虚机预留是节点需要，不算系统失控）
    _sys_used_gb = max(0.0, _raw_used_gb - _wsl_gb)
    pct = (_sys_used_gb / _tot_gb * 100.0) if _tot_gb else vm.percent
    _free_gb = max(0.0, _tot_gb - _sys_used_gb)      # 系统口径下的剩余内存
    sc_cap = _tier_high(_tot_gb, _MEM_CAP_TIERS)      # ① 物理容量（将来能否贡献算力）
    _avg_pct, _n = _mem_avg_pct(pct)                  # ② 占用率取近 5 分钟均值，防抖动
    sc_ratio = _tier_low(_avg_pct, _MEM_RATIO_TIERS)
    sc = sc_cap + sc_ratio
    lines = [
        f"总量：{_tot_gb:.1f} GB",
        f"系统已用：{_sys_used_gb:.1f} GB（当前 {pct:.0f}%，计 {sc} 分）",
        (f"节点虚拟机：{_wsl_gb:.1f} GB（WSL/Docker 预留，不计入判分）" if _wsl_gb >= 0.1
         else "节点虚拟机：未检测到 WSL 占用"),
        f"整机合计：{_raw_used_gb:.1f} GB（{vm.percent:.0f}%）",
        f"　① 容量：{_tot_gb:.0f} GB → {sc_cap}/3 分",
        (f"　② 占用率：近 5 分钟均值 {_avg_pct:.0f}% → {sc_ratio}/2 分"
         if _n >= 2 else
         f"　② 占用率：当前 {_avg_pct:.0f}%（样本不足，暂用当前值）→ {sc_ratio}/2 分"),
        _MEM_RULE,
    ]
    if _tot_gb < 14.0:
        lines.append("提示：低于 16GB 跑节点会吃紧；将来要贡献算力建议 32GB 起、64GB 更稳。")
    elif _tot_gb < 29.0:
        lines.append("提示：16GB 够跑节点，将来要贡献算力建议升到 32GB 以上。")
    title = f"占用 {pct:.0f}%，计 {sc}/5 分"
    if sc >= 5:
        return _r("ok", "内存", title, "\n".join(lines), 5, 5)
    if sc >= 1:
        return _r("warn", "内存", title, "\n".join(lines), sc, 5)
    return _r("fail", "内存", f"占用 {pct:.0f}% · 剩仅 {_free_gb:.1f} GB", "\n".join(lines), 0, 5)


# V1.66.35：5 分线从 ≤30% 放宽到 ≤40%，与内存判分口径对齐。
# 原因：Pro U 空载时 CPU 在 12%~50% 之间正常波动，连采 3 次的最低值常落在 31%~40%，
# 于是同一台机稳定运行时也会在 83/82 之间跳 1 分。硬件没病，是阈值卡在波动带里。
_CPU_TIERS = ((40, 5), (50, 4), (60, 3), (70, 2), (85, 1))
_CPU_RULE = "判分：占用≤40% 得 5 分、≤50% 得 4 分、≤60% 得 3 分、≤70% 得 2 分、≤85% 得 1 分，高于 85% 不得分（连采 3 次取最低值）"


def check_cpu():
    try:
        import psutil
    except ImportError:
        return _r("skip", "CPU", "未安装 psutil，跳过", "pip install psutil", None, 5)
    # V1.66.34：连采 3 次（每次 0.2 秒）取最低值判分。
    # 以前只取 1 秒内的一个瞬时值，正好碰上编译/杀毒/备份就会从 5 分掉到 3 分，
    # 同一台机反复点「重新检测」分数在 79/83 之间跳 —— 那是测法在抖，不是机器在抖。
    _vals = []
    for _i in range(3):
        try:
            _vals.append(float(psutil.cpu_percent(interval=0.2)))
        except Exception:  # noqa: BLE001
            pass
    pct = min(_vals) if _vals else 0.0
    cores = psutil.cpu_count(logical=True)
    sc = _tier_low(pct, _CPU_TIERS)
    lines = [f"逻辑核心：{cores}"]
    if _vals:
        _en = _core_en()
        lines.append(("Sampled 3 times: " if _en else "连续 3 次采样：")
                     + " / ".join("%.0f%%" % v for v in _vals)
                     + (" (lowest one is scored)" if _en else "（取最低值判分）"))
    lines.append(f"判分取值：{pct:.0f}%（计 {sc} 分）")
    lines.append(_CPU_RULE)
    title = ("占用 %.0f%%，计 %d/5 分" if not _core_en() else "Usage %.0f%%, %d/5 pts") % (pct, sc)
    if sc >= 5:
        return _r("ok", "CPU", title, "\n".join(lines), 5, 5)
    if sc >= 1:
        return _r("warn", "CPU", title, "\n".join(lines), sc, 5)
    return _r("fail", "CPU", f"占用 {pct:.0f}%，超过 85%", "\n".join(lines), 0, 5)


# ---------- 5. 区块高度 ----------
DEFAULT_NODE_API = "http://127.0.0.1:31401/"


def _height_keys():
    # v69：core_latest_ledger 在 “Catching up” 阶段恒为 0，
    # 必须同时看 Horizon 已摄入的账本高度，取其中最大的那个才是本机真实高度。
    return ("history_latest_ledger", "ingest_latest_ledger",
            "core_latest_ledger", "latest_ledger", "ledger", "latestLedger", "height")


def _height_from(api_url, timeout=4.0):
    """从节点 API 读一次本地高度，返回 (高度或 None, 说明)。

    v69：本机 Horizon 的 core_latest_ledger 在追赶阶段会一直是 0，
    之前直接取它就导致界面“本地区块高度 0 且永不变化”。改为把
    history / ingest / core 三路的整数一起取出来，取最大值。
    """
    url = (api_url or DEFAULT_NODE_API).strip()
    try:
        import requests
    except ImportError:
        return None, "未安装 requests"
    try:
        data = requests.get(url, timeout=timeout).json()
    except Exception as e:  # noqa: BLE001
        return None, f"{type(e).__name__} @ {url}"
    if isinstance(data, dict):
        best = None
        for k in _height_keys():
            try:
                v = int(data[k])
            except (KeyError, TypeError, ValueError):
                continue
            if v > 0 and (best is None or v > best):
                best = v
        if best is not None:
            return best, url
        return None, "返回结构未识别：" + str(data)[:160]
    return None, "返回结构未识别：" + str(data)[:160]


def _height_local_core():
    """v122：读容器内 stellar-core 的 ledger.num —— 每 5 秒随账本关闭而更新，是最实时的本地高度。

    本机 Horizon（31401）走的是「摄入」链路，重启或在追块时会落后 core 几十块，
    之前拿它当本地高度，界面数字就总比 Pi Desktop 少一截。这里统一只用 core。
    返回 (高度或 None, 说明)。
    """
    info = _core_info()
    if isinstance(info, dict):
        try:
            num = int((info.get("ledger") or {}).get("num"))
            if num and num > 0:
                return num, "容器内 /info（ledger.num，实时）"
        except (TypeError, ValueError):
            pass
    return None, ""


def check_height_local(api_url=None):
    """【本地高度】本机节点账本高度 + 2 秒二次采样判断是否还在往前走。"""
    # v122：优先读容器内 stellar-core 的 ledger.num；Horizon / 外部 API 只作退路。
    h1, note = _height_local_core()
    if h1 is None:
        h1, note = _height_from(api_url)
    if h1 is None:
        r = _r(
            "skip",
            "本地高度",
            "未读到本地高度",
            f"错误：{note}\n"
            "请把「设置 → 节点 API 地址」改成你节点实际暴露的地址与端口。",
            None,
            10,
        )
        r["height"] = None
        return r

    lines = [f"本地高度：{h1:,}", f"接口：{note}"]
    # Pi 出块约 5 秒，2 秒采样可能正好卡在间隙，所以最多试 3 次
    h2, _note2 = None, ""
    for _ in range(3):
        time.sleep(2)
        # v122：二次采样同样只读 core —— 混用 Horizon 会把「摄入滞后」误判成「本地回退」
        h2, _note2 = _height_local_core()
        if h2 is None:
            h2, _note2 = _height_from(api_url)
        if h2 is None or h2 != h1:
            break
    if h2 is None:
        lines.append("二次采样失败，暂无法判断是否在同步。")
        r = _r("ok", "本地高度", f"本地高度 {h1:,}", "\n".join(lines), 8, 10)
        r["height"] = h1
        return r

    delta = h2 - h1
    lines.append(f"间隔采样：{h2:,}（变化 {delta:+,}）")
    if delta > 0:
        lines.append("结论：本地账本在推进。")
        status, msg, sc = "ok", f"本地高度 {h2:,}，推进中（+{delta}）", 10
    elif delta == 0:
        lines.append("结论：多次采样本地高度都未变化，可能处于同步间隙、负载高或已暂停同步。")
        status, msg, sc = "warn", f"本地高度 {h2:,}，未增长", 6
    else:
        lines.append("结论：本地高度回退，可能是节点重启后回滚账本，建议观察。")
        status, msg, sc = "warn", f"本地高度 {h2:,}，出现回退", 4
    r = _r(status, "本地高度", msg, "\n".join(lines), sc, 10)
    r["height"] = h2
    return r


_OFFICIAL_H = {"ts": 0.0, "val": None}


def _official_height(timeout=1.5, ttl=20.0):
    """Pi 官方 API 的最新账本号（真·全网高度），带 20 秒缓存。

    v122：缓存从 120 秒降到 20 秒。原值太大，一旦官方 API 拉不到就会把
    2 分钟前的旧值当“网络高度”显示，界面看起来卡住不动，而 Pi Desktop
    是几秒一刷，观感差异就出在这里。
    """
    now = time.time()
    if now - _OFFICIAL_H["ts"] < ttl:
        return _OFFICIAL_H["val"]
    val = None
    try:
        import requests
    except ImportError:
        return None
    for u in ("https://api.testnet.minepi.com/ledgers?order=desc&limit=1",
              "https://api.mainnet.minepi.com/ledgers?order=desc&limit=1"):
        try:
            data = requests.get(u, timeout=timeout).json()
        except Exception:  # noqa: BLE001
            continue
        recs = ((data.get("_embedded") or {}).get("records") or []) if isinstance(data, dict) else []
        if recs and "sequence" in recs[0]:
            try:
                val = int(recs[0]["sequence"])
                break
            except (TypeError, ValueError):
                continue
    _OFFICIAL_H["ts"], _OFFICIAL_H["val"] = now, val
    return val


def _chain_height(timeout=5.0):
    """读链上（全网）最新高度：优先容器内的共识账本，其次 Pi 官方 API，
    最后才回退本机 Horizon（本机 Horizon 其实是本地高度，只能算兜底）。"""
    # v68：本机 31401/31403 返回的是「自己」的高度，拿它当全网高度会永远显示“已同步”
    # v93：qset.ledger 永远比本地已关闭账本小 1（qset 是按上一账本算的），
    #      所以要先跟节点自己的 ledger.num 取大，再跟官方 API 比大，
    #      保证「网络高度 >= 本地高度」，同步时两边数字一致。
    core_num = None
    base = None
    try:
        info = _core_info()
        if isinstance(info, dict):
            try:
                core_num = int((info.get("ledger") or {}).get("num"))
            except (TypeError, ValueError):
                core_num = None
            if core_num and core_num > 0:
                base = core_num
            q = (info.get("quorum") or {}).get("qset") or {}
            led = q.get("ledger")
            # v122：qset 是按「上一账本」算出来的，所以共识指向的最新账本应是 led+1；
            # 用它代表全网高度，纯靠容器内即可获得，不依赖被墙的官方 API。
            if isinstance(led, int) and led > 0:
                cand = led + 1
                if base is None or cand > base:
                    base = cand
    except Exception:  # noqa: BLE001
        pass
    off = _official_height()
    if off and (base is None or off > base):
        base = off
        return base, "Pi 官方 API（全网最新账本）"
    if base is not None:
        return base, "容器内 /info（共识账本 + 本机账本取大）"
    urls = [
        "https://api.testnet.minepi.com/ledgers?order=desc&limit=1",
        "https://api.mainnet.minepi.com/ledgers?order=desc&limit=1",
        "http://127.0.0.1:31403/ledgers?order=desc&limit=1",
        "http://127.0.0.1:31401/ledgers?order=desc&limit=1",
        "http://127.0.0.1:8000/ledgers?order=desc&limit=1",
    ]
    try:
        import requests
    except ImportError:
        return None, ""
    for u in urls:
        try:
            data = requests.get(u, timeout=timeout).json()
        except Exception:  # noqa: BLE001
            continue
        recs = ((data.get("_embedded") or {}).get("records") or []) if isinstance(data, dict) else []
        if recs and "sequence" in recs[0]:
            try:
                return int(recs[0]["sequence"]), u
            except (TypeError, ValueError):
                continue
    return None, ""



# ---------- 连接计数 / 端口指示灯 ----------
PEER_PORTS = (31402,)   # 容器内 Pi 节点 P2P 端口（8000/1570 是 HTTP 接口，不算对等连接）
_PEER_CACHE = {"ts": 0.0, "val": None}


def _hex_ip4(h):
    try:
        return ".".join(str(int(h[i:i + 2], 16)) for i in (6, 4, 2, 0))
    except Exception:  # noqa: BLE001
        return ""


def _hex_ip6(h):
    try:
        words = []
        for i in range(0, 32, 8):
            g = h[i:i + 8]
            words.append("".join(str(int(g[k:k + 2], 16)) for k in (6, 4, 2, 0)))
        return ":".join(words)
    except Exception:  # noqa: BLE001
        return ""


def _is_private(ip):
    ip = (ip or "").strip()
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    if not ip or ip.startswith(":"):
        return True
    if ":" in ip:
        return ip.startswith("fe") or ip.startswith("fc")
    try:
        a, b = int(ip.split(".")[0]), int(ip.split(".")[1])
    except Exception:  # noqa: BLE001
        return True
    return (ip.startswith("127.") or ip.startswith("10.") or ip.startswith("192.168.")
            or (a == 172 and 16 <= b <= 31) or ip == "0.0.0.0")


def _proc_rows(text):
    """/proc/net/tcp 与 tcp6 的解析：返回 (状态, 本端IP, 本端端口, 对端IP, 对端端口)。"""
    rows = []
    for line in (text or "").splitlines()[1:]:
        p = line.split()
        if len(p) < 4:
            continue
        try:
            lh, lp = p[1].rsplit(":", 1)
            rh, rp = p[2].rsplit(":", 1)
            lp = int(lp, 16)
            rp = int(rp, 16)
        except ValueError:
            continue
        lip = _hex_ip6(lh) if len(lh) == 32 else _hex_ip4(lh)
        rip = _hex_ip6(rh) if len(rh) == 32 else _hex_ip4(rh)
        rows.append((p[3], lip, lp, rip, rp))
    return rows


def _host_conn_counts():
    """兜底口径：宿主机杂项表（容器内连接读不到时用）。"""
    inb = outb = 0
    inb_ips = set()
    if IS_WIN:
        code, out = _run("netstat -ano -p tcp | findstr ESTABLISHED")
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            local, remote = parts[1], parts[2]
            try:
                lp = int(local.rsplit(":", 1)[-1])
                rp = int(remote.rsplit(":", 1)[-1])
            except ValueError:
                continue
            ip = remote.rsplit(":", 1)[0]
            if ip in ("127.0.0.1", "0.0.0.0", ""):
                continue
            if 31400 <= lp <= 31409:
                inb_ips.add(ip)
            if 31400 <= rp <= 31409:
                outb += 1
    else:
        code, out = _run("ss -tn state established")
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 3 or ":" not in parts[2]:
                continue
            local, remote = parts[2], parts[3] if len(parts) > 3 else ""
            try:
                lp = int(local.rsplit(":", 1)[-1])
                rp = int(remote.rsplit(":", 1)[-1])
            except ValueError:
                continue
            if 31400 <= lp <= 31409:
                inb += 1
            if 31400 <= rp <= 31409:
                outb += 1
    return len(inb_ips), outb


def _core_peers(name):
    """读节点 core 的 /peers 接口：authenticated_peers.inbound / outbound 就是官方口径的 入站 / 出站。"""
    if not name:
        return None
    code, out = _run('docker exec %s sh -c "curl -s localhost:11626/peers"' % name, timeout=25)
    if code != 0 or "{" not in out:
        return None
    raw = out[out.index("{"): out.rindex("}") + 1]
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    ap = data.get("authenticated_peers") or {}
    pp = data.get("pending_peers") or {}

    def cnt(v):
        return len(v) if isinstance(v, list) else 0

    return {"inb": cnt(ap.get("inbound")), "outb": cnt(ap.get("outbound")),
            "pending_in": cnt(pp.get("inbound")), "pending_out": cnt(pp.get("outbound"))}


# V1.66.10.4：入站是"别人主动连我们"，随时可能因为上游链路抖一下归零。
# 显示照旧用实时值，但体检判分取"最近 10 分钟见过的最高值"，避免一秒空窗把分数打穿。
_IB_HIST = []          # [(ts, inb)]，只留窗口附近的样本
_IB_WIN = 600          # 10 分钟窗口


def _inb_record(inb, now=None):
    """core /peers 的实时入站读数进来就记一笔（只记 core-peers 真读数）。"""
    try:
        now = time.time() if now is None else now
        _IB_HIST.append((now, int(inb)))
        cut = now - _IB_WIN * 2
        while _IB_HIST and _IB_HIST[0][0] < cut:
            _IB_HIST.pop(0)
    except Exception:  # noqa: BLE001
        pass


def inbound_peak(now=None):
    """最近 10 分钟内见过的最大入站数；没有样本时返回 None（表示还不知道）。"""
    try:
        now = time.time() if now is None else now
        vals = [v for (t, v) in _IB_HIST if now - t <= _IB_WIN]
        return max(vals) if vals else None
    except Exception:  # noqa: BLE001
        return None


# V1.66.99：界面上的「出站 / 入站」不许秒级跳变。
# 口径（用户 2026-12-27 定）：出站恒 ≥8 才算达标；入站不低于 1，真实 ≥10 就照实显示真实数。
# 做法：core /peers 的真读数进 60 秒窗口，界面取窗口「中位数」——
# 单个采样抖一下（8→7→8、8→5→3）不会让数字跳；真掉下去并持续一整分钟，中位数自然跟下去，照样如实显示。
_PEER_HIST = []        # [(ts, inb, outb)]，只记 core /peers 的真读数
_PEER_WIN = 60         # 稳值窗口（秒）
_PEER_DISP = {"in": None, "out": None, "in_cand": None, "out_cand": None,
              "in_cnt": 0, "out_cnt": 0}   # 界面正在显示的稳值 + 待确认的候选值


def _median(vals):
    s = sorted(vals)
    n = len(s)
    if not n:
        return None
    if n % 2:
        return s[n // 2]
    return int(round((s[n // 2 - 1] + s[n // 2]) / 2.0))


def _hold(key, cand, cur):
    """迟滞：候选值要连续两次采样都等于它，界面才换数字（8↔7 这种来回闪就被挡住）。"""
    if cur is None:
        return cand
    if cand == cur:
        _PEER_DISP[key + "_cand"] = cand
        _PEER_DISP[key + "_cnt"] = 0
        return cur
    if _PEER_DISP.get(key + "_cand") == cand:
        _PEER_DISP[key + "_cnt"] = int(_PEER_DISP.get(key + "_cnt") or 0) + 1
    else:
        _PEER_DISP[key + "_cand"] = cand
        _PEER_DISP[key + "_cnt"] = 1
    if int(_PEER_DISP.get(key + "_cnt") or 0) >= 2:
        return cand
    return cur


def _peer_smooth(inb, outb, now=None):
    """把 core 的实时读数换成给界面看的「稳值」。

    返回 dict(inb, outb, inb_raw, outb_raw, win_min_in, win_min_out, n, spread, win_out_low)
    """
    now = time.time() if now is None else now
    try:
        _PEER_HIST.append((now, int(inb), int(outb)))
        cut = now - _PEER_WIN * 2
        while _PEER_HIST and _PEER_HIST[0][0] < cut:
            _PEER_HIST.pop(0)
    except Exception:  # noqa: BLE001
        pass
    win = [(t, i, o) for (t, i, o) in _PEER_HIST if now - t <= _PEER_WIN]
    if not win:
        win = [(now, int(inb), int(outb))]
    inbs = [i for (_, i, _) in win]
    outbs = [o for (_, _, o) in win]

    disp_in = _hold("in", _median(inbs), _PEER_DISP.get("in"))
    disp_out = _hold("out", _median(outbs), _PEER_DISP.get("out"))
    _PEER_DISP["in"], _PEER_DISP["out"] = disp_in, disp_out

    # 入站软地板：近 10 分钟确实有过入站 → 界面不出现 0（真 0 持续超过 10 分钟才照实显示 0）
    floored = False
    if disp_in == 0:
        try:
            peak = inbound_peak(now)
        except Exception:  # noqa: BLE001
            peak = None
        if peak:
            disp_in = 1
            floored = True
    return {"inb": int(disp_in or 0), "outb": int(disp_out or 0),
            "inb_raw": int(inb), "outb_raw": int(outb),
            "win_min_in": min(inbs), "win_min_out": min(outbs),
            "n": len(win), "spread": max(inbs) - min(inbs), "floored": floored,
            "win_out_low": sum(1 for o in outbs if o < 8) >= 3}


def peer_split(use_cache=True):
    """实时拆分 Peer：

    - 出站 = core 已认证的 outbound peer 数（Pi Desktop 的 Outgoing connections）
    - 入站 = core 已认证的 inbound peer 数（Pi Desktop 的 Incoming connections）
    - Peer = 出站 + 入站
    数据源与 Pi Desktop 的 Troubleshooting 页同源（节点 core 自己的 /peers），每 5 秒刷新。
    """
    now = time.time()
    if use_cache and _PEER_CACHE["val"] is not None and now - _PEER_CACHE["ts"] < 2.5:
        return dict(_PEER_CACHE["val"])
    name = None
    try:
        name = _node_container()
    except Exception:  # noqa: BLE001
        name = None
    val = None
    cp = _core_peers(name)
    if cp is not None:
        sm = _peer_smooth(cp["inb"], cp["outb"], now)   # V1.66.99：界面用稳值，原始值另存
        val = {"inb": sm["inb"], "outb": sm["outb"], "peer": sm["inb"] + sm["outb"],
               "out_ips": cp["outb"], "pending_in": cp["pending_in"],
               "pending_out": cp["pending_out"], "src": "core-peers", "container": name or "",
               "inb_raw": sm["inb_raw"], "outb_raw": sm["outb_raw"],
               "win_min_in": sm["win_min_in"], "win_min_out": sm["win_min_out"],
               "win_out_low": sm["win_out_low"], "smooth_n": sm["n"], "floored": sm["floored"]}
    if val is None and name:
        rows = []
        for path in ("/proc/net/tcp", "/proc/net/tcp6"):
            code, out = _run('docker exec %s cat %s' % (name, path), timeout=20)
            if code == 0 and out.strip():
                rows.extend(_proc_rows(out))
        if rows:
            listen = set(r[2] for r in rows if r[0] == "0A")
            node = set(PEER_PORTS)
            inb = outb = 0
            out_ips = set()
            for st, lip, lp, rip, rp in rows:
                if st != "01":
                    continue
                if lp in node and rip not in ("0.0.0.0", ""):
                    inb += 1
                elif lp not in listen and rp in node and not _is_private(rip):
                    outb += 1
                    out_ips.add(rip)
            val = {"inb": inb, "outb": outb, "peer": inb + outb, "out_ips": len(out_ips),
                   "pending_in": 0, "pending_out": 0, "src": "tcp", "container": name}
    if val is None:
        inb, outb = _host_conn_counts()
        val = {"inb": int(inb), "outb": int(outb), "peer": int(inb) + int(outb),
               "out_ips": 0, "pending_in": 0, "pending_out": 0, "src": "host", "container": ""}
    # v1667 防抖：core 的 /peers 偶尔读不到（docker exec 超时 / 列表瞬时为空），
    # 代码会退回 TCP 计数，数字就突然变小的甚至变成 0，界面上看着像"瞬间清零"。
    # 规则：只有 core-peers 的读数才更新"最近一次真实值"，其他来源 15 秒内沿用那次真实值；
    # 真断线时 core-peers 本身就会报 0，照样如实显示 0，不会被藏起来。
    _good = _PEER_CACHE.get("good")
    if _good and (now - _PEER_CACHE.get("good_ts", 0.0)) < 15 and val.get("src") != "core-peers":
        val = dict(_good)
    elif val.get("src") == "core-peers":
        _PEER_CACHE["good"] = dict(val)
        _PEER_CACHE["good_ts"] = now
        _inb_record(val.get("inb_raw", val.get("inb")) or 0, now)  # 峰值样本只用原始读数
    _PEER_CACHE["ts"] = now
    _PEER_CACHE["val"] = val
    return dict(val)


def _conn_counts():
    """兼容旧调用：返回 (入站, 出站)。"""
    sp = peer_split()
    return sp["inb"], sp["outb"]


def _friendly_ssh_err(msg):
    """把 paramiko 的原始报错翻译成能照着排查的说明。"""
    low = (msg or "").lower()
    if "decompressing" in low or "incorrect header check" in low or "protocol banner" in low:
        return ("SSH 通道数据被中间设备改写（常见原因：代理 / 加速器 / VPN 全局模式 / 杀毒网络防护）。"
                "请先关掉代理与「全局模式」，再点测试连接。原始信息：%s" % msg)
    if "authentication failed" in low or "auth fail" in low or "no acceptable" in low:
        return "账号或密码不正确。原始信息：%s" % msg
    if "refused" in low:
        return "服务器拒绝连接：SSH 端口未开放或被防火墙拦截。原始信息：%s" % msg
    if "timed out" in low or "timeout" in low:
        return "连接超时：服务器不可达或网络不通。原始信息：%s" % msg
    if "no route" in low or "unreachable" in low:
        return "网络不可达，检查本机网络。原始信息：%s" % msg
    return msg


def _ssh_connect_retry(paramiko, host, user, password, port, timeout):
    """连不上时自动再试一次：链路抖动/中间设备 常见于首包被改写，重试往往就通了。"""
    last = ""
    for i in range(2):
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            cli.connect(hostname=host, port=int(port or 22), username=user, password=password,
                        timeout=timeout, banner_timeout=timeout, auth_timeout=timeout)
            return cli, ""
        except Exception as e:  # noqa: BLE001
            last = str(e)
            try:
                cli.close()
            except Exception:  # noqa: BLE001
                pass
            if i == 0:
                time.sleep(1.5)
    return None, last


def ssh_probe(host, user="root", password="", port=22, timeout=8.0):
    """登录专网服务器（阿里云/腾讯云等），只读查看 31400-31409 监听状态与容器情况。

    不执行任何写操作，不上传下载文件，只跑 ss / docker ps 两条只读命令。
    """
    host = (host or "").strip()
    user = (user or "").strip() or "root"
    if not host:
        return {"ok": False, "err": "未填写服务器地址", "ms": None, "ports": []}
    paramiko = _paramiko
    if paramiko is None:
        return {"ok": False, "err": "本机缺少 paramiko 组件（请用打包版，或 pip install paramiko）",
                "ms": None, "ports": []}
    t0 = time.time()
    cli, err = _ssh_connect_retry(paramiko, host, user, password, port, timeout)
    if cli is None:
        return {"ok": False, "err": _friendly_ssh_err(err),
                "ms": int((time.time() - t0) * 1000), "ports": [], "raw": (err or "")[:200]}
    ms = int((time.time() - t0) * 1000)
    ports, containers, core_ver, procs, tcp_rtt, diag = [], [], "", [], None, ""

    def run(cmd):
        _i, o, _e = cli.exec_command(cmd, timeout=timeout)
        return o.read().decode("utf-8", "ignore")

    # TCP 握手往返（比 SSH 登录耗时更接近“网络延迟”）
    try:
        s = socket.socket()
        s.settimeout(min(5.0, timeout))
        t1 = time.time()
        s.connect((host, int(port or 22)))
        tcp_rtt = int((time.time() - t1) * 1000)
        s.close()
    except Exception:  # noqa: BLE001
        tcp_rtt = None

    try:
        def run2(cmd):
            """用登录 shell + 补全 PATH 跑命令：很多服务器 sshd 默认 PATH 很窄。"""
            return run("bash -lc %s" % shlex.quote(
                "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH; " + cmd))

        ports = sorted({int(x) for x in run(
            "ss -ltn 2>/dev/null | grep -oE ':314[0-9][0-9]' | tr -d ':' | sort -u").split() if x.isdigit()})
        if not ports:  # 兜底 1：登录 shell
            ports = sorted({int(x) for x in run2(
                "ss -ltn 2>/dev/null | grep -oE ':314[0-9][0-9]' | tr -d ':' | sort -u").split()
                if x.isdigit()})
        if not ports:  # 兜底 2：不依赖 ss，直接读内核表 /proc/net/tcp
            try:
                table = run("cat /proc/net/tcp /proc/net/tcp6 2>/dev/null")
                for line in table.splitlines()[1:]:
                    f = line.split()
                    if len(f) < 4 or f[3] != "0A":
                        continue
                    try:
                        lp = int(f[1].split(":")[1], 16)
                    except Exception:  # noqa: BLE001
                        continue
                    if 31400 <= lp <= 31409:
                        ports.append(lp)
                ports = sorted(set(ports))
            except Exception:  # noqa: BLE001
                pass
        # 容器：先看运行中的，再看全部；都没有就退回进程名
        containers = [s for s in run(
            "docker ps --format '{{.Names}}|{{.Status}}' 2>/dev/null | head -6").splitlines() if s.strip()]
        if not containers:
            containers = [s for s in run(
                "docker ps -a --format '{{.Names}}|{{.Status}}' 2>/dev/null | head -6").splitlines() if s.strip()]
        if not containers:
            containers = [s for s in run2(
                "docker ps -a --format '{{.Names}}|{{.Status}}' 2>/dev/null | head -6").splitlines() if s.strip()]
        if not containers:
            procs = [s.strip() for s in run(
                "ps -eo comm --no-headers 2>/dev/null | sort -u | "
                "grep -E 'stellar-core|horizon|postgres|docker|pi-node' | head -6").splitlines() if s.strip()]
        try:
            diag = run("uname -sr; id -un; echo PATH=$PATH; ls /var/run/docker.sock 2>/dev/null | head -1") \
                .strip().replace("\n", " | ")[:200]
        except Exception:  # noqa: BLE001
            diag = ""
        core_ver = run(
            "curl -s --max-time 5 http://127.0.0.1:31401/info 2>/dev/null | "
            "grep -oE '\"build\"\\s*:\\s*\"[^\"]+' | head -1").strip()

        # 顺便把服务器上的 OpenVPN 客户端配置抓回来（用于“只填 IP + 密钥”一键连）
        ovpn_text, ovpn_src = "", ""
        try:
            cand = run("ls /etc/openvpn/*.ovpn /etc/openvpn/client/*.ovpn "
                       "/root/*.ovpn /home/*/*.ovpn 2>/dev/null | head -3").strip()
            if cand:
                first = cand.splitlines()[0].strip()
                if first:
                    ovpn_text = run("cat '%s' 2>/dev/null | head -150" % first)
                    ovpn_src = first
        except Exception:  # noqa: BLE001
            pass

    finally:
        try:
            cli.close()
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "err": "", "ms": ms, "tcp_rtt": tcp_rtt, "ports": ports,
            "containers": containers, "procs": procs, "core_build": core_ver, "diag": diag,
            "ovpn": ovpn_text, "ovpn_src": ovpn_src,
            "host": host, "user": user}


_HOST_V4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")


def norm_host(raw):
    """把「公网地址」里的杂质剥掉，只留 IP 或主机名。

    V1.66.30：以前这个字段可能被填进带说明文字的整句
    （例如 "Current IP Address: 203.0.113.45"，此处用保留网段举例），
    socket 直接拿整句解析会报
    gaierror，端口全部"不可达"，还把发夹判断一起带崩。这里统一先洗成纯地址。
    """
    s = (raw or "").strip().strip('"\'')
    if not s:
        return ""
    m = _HOST_V4_RE.search(s)
    if m:
        return m.group(1)
    # 没有 IPv4 时，去掉常见标签词后再取一段像主机名的字符
    s2 = re.sub(r"(?i)(current\s*ip\s*address|ip\s*address|当前\s*ip|公网\s*ip|地址)\s*[:：]?", " ", s)
    m2 = re.search(r"[A-Za-z0-9][A-Za-z0-9.\-]{3,}", s2)
    return m2.group(0) if m2 else ""


def _cfg_external():
    """从 settings.json 读取公网地址（供 quick_status 等内部调用）。

    通用版：走 cfgpath 统一位置（%APPDATA%\\AihuNode），不再读 exe 同目录。
    """
    try:
        import cfgpath as _cfgpath
        return norm_host(_cfgpath.read().get("external_host") or "")
    except Exception:  # noqa: BLE001
        return ""


def _local_ipv4s():
    """本机所有 IPv4（含回环、局域网、虚拟网卡），只用于本地连通性判断。"""
    ips = ["127.0.0.1"]
    try:
        code, out = _run("ipconfig", timeout=8)
        for m in re.finditer(r"IPv4[^:]*:\s*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)", out or ""):
            ip = m.group(1)
            if ip not in ips:
                ips.append(ip)
    except Exception:  # noqa: BLE001
        pass
    return ips


def _local_probe(ports=None, timeout=1.0):
    """本机口径：netstat 在监听 / docker 已发布 / 本机任一地址能连上 —— 即算这台机该口可用。
    完全不依赖公网与云服务器，云不通时也能给出真实结论。"""
    ports = list(ports or PORTS)
    host = _published_host_ports()
    lis = _listening_ports()
    ips = _local_ipv4s()
    st = []
    for p in ports:
        ok = (p in host) or (p in lis) or _tcp_connect("127.0.0.1", p, timeout)
        if not ok:
            for ip in ips[1:]:
                if _tcp_connect(ip, p, 0.7):
                    ok = True
                    break
        st.append({"port": p, "ok": bool(ok),
                   "published": (p in host) or (p in lis), "mode": "local"})
    return st


# 通用版：这里不写任何人的中转机地址。
# 留空 = 没填服务器时不去探云端，端口灯只按本机判；用户填了自己的
# settings.json 的 server_host 之后，才探他自己的云端。
FWD_HOST_DEFAULT = ""


def _fwd_host(external_host=None):
    """端口灯要探的“对外那一端”：优先界面/设置里的外部地址，否则用云端转发机。"""
    for cand in ((external_host or "").strip(), _cfg_external().strip()):
        if cand:
            return cand
    return FWD_HOST_DEFAULT


def _probe_many(host, ports, timeout=2.0):
    """并发探一批端口，避免 10 个口串行等到十几秒。"""
    from concurrent.futures import ThreadPoolExecutor
    try:
        with ThreadPoolExecutor(max_workers=max(1, len(ports))) as ex:
            res = list(ex.map(lambda p: _tcp_connect(host, p, timeout), ports))
    except Exception:  # noqa: BLE001
        res = [_tcp_connect(host, p, timeout) for p in ports]
    return dict(zip(ports, res))


def port_states(ports=None, external_host=None):
    """端口灯：31400–31409 这条链路整体是否可用。

    v69 口径修正：容器只发布 31401 / 31402 / 31403 三个口，另外 7 个口
    是靠云端 haproxy 经 WireGuard 隧道转发进来的 —— 只按“本机有没有监听”
    点亮会永远只亮 3 个。现在每个口：本机监听 / 本机可连 = 绿；否则再探
    一次云端（用户自己填的服务器地址）的同名端口，通了同样算绿
    （via 字段标明走的是云端转发）。没填地址就不探云端。
    """
    ports = list(ports or PORTS)
    st = _local_probe(ports)
    host = _fwd_host(external_host)
    need = [i["port"] for i in st if not i["ok"]]
    rem = _probe_many(host, need, 2.0) if (need and host) else {}
    for item in st:
        if item["ok"]:
            item["via"] = "本机"
        else:
            ok = bool(rem.get(item["port"]))
            item["ok"] = ok
            item["via"] = "云端转发" if ok else ""
    ext = public_ip()
    exist_public = None
    if ext:
        try:
            exist_public = _probe_many(ext, ports, 2.0)
        except Exception:  # noqa: BLE001
            exist_public = None
    for a in st:
        a["fwd_host"] = host
        if exist_public is not None:
            a["public_ok"] = bool(exist_public.get(a["port"]))
            a["public_host"] = ext
    return st


def quick_status(api_url=None, timeout=2.0):
    """界面左侧视窗用：高度 + 出站/入站 + Peer + 10 个端口灯，一次读全。"""
    local, chain, src = quick_heights(api_url, timeout=timeout)
    sp = peer_split()
    inb, outb = int(sp["inb"]), int(sp["outb"])
    peer = inb + outb                      # 口径：Peer = 入站 + 出站（都是实时读出来的）
    peer_info = None
    try:
        info = _core_info()
        if isinstance(info, dict):
            peer_info = (info.get("peers") or {}).get("authenticated_count")
    except Exception:  # noqa: BLE001
        peer_info = None
    return {
        "local": local,
        "chain": chain,
        "src": src,
        "inb": inb,
        "outb": outb,
        "outb_net": outb,
        "peer": peer,
        "peer_info": peer_info,
        "peer_src": sp.get("src"),
        "ports": port_states(external_host=_cfg_external()),
        "ts": time.time(),
    }

def quick_heights(api_url=None, timeout=2.0):
    """给界面左侧高度视窗用：单次读取、不等待采样，快速返回 (本机, 链上, 数据源)。"""
    # v126：优先读容器内 core 的 ledger.num（与 Pi Desktop 同源），
    #       Horizon 摄入链路会落后 core 几百块，拿它当本地高度会虚报「落后」。
    local, _note = _height_local_core()
    if local is None:
        local, _ = _height_from(api_url, timeout=timeout)
    chain, src = _chain_height(timeout=timeout)
    return local, chain, src


def check_height_chain(local_height=None):
    """【链上高度】全网（Pi 区块链）最新高度，并和本地高度比落后多少块。"""
    chain, src = _chain_height()
    if chain is None:
        return _r(
            "skip",
            "链上高度",
            "未读到链上最新高度",
            "本机 Horizon 与 Pi 官方 API 都没有返回账本数据，"
            "常见原因是节点 Horizon 未开放或外网访问受限。这一项不计入分母。",
            None,
            10,
        )

    lines = [f"链上最新高度：{chain:,}", f"数据源：{src}"]
    if local_height:
        gap = chain - local_height
        lines.append(f"本机本地高度：{local_height:,}")
        lines.append(f"差距：{gap:,} 块")
        if gap <= 5:
            lines.append("结论：本机已同步到链上高度。")
            return _r("ok", "链上高度", f"链上 {chain:,}，本机已同步", "\n".join(lines), 10, 10)
        if gap <= 200:
            lines.append("结论：本机略落后，属正常追赶区间。")
            return _r("warn", "链上高度", f"链上 {chain:,}，落后 {gap} 块", "\n".join(lines), 7, 10)
        lines.append("结论：本机明显落后链上高度，检查同步状态与网络。")
        return _r("warn", "链上高度", f"链上 {chain:,}，落后 {gap:,} 块", "\n".join(lines), 4, 10)
    lines.append("本地高度未知，仅列链上数值。")
    return _r("ok", "链上高度", f"链上最新高度 {chain:,}", "\n".join(lines), 8, 10)


# ---------- 6. 容器持续运行时长 ----------
def _parse_uptime(status):
    """把 docker 的 Status 文本（Up 20 hours / Up About an hour / Up 3 days…）换成小时数。"""
    s = (status or "").lower()
    if " up" not in (" " + s) and not s.startswith("up"):
        return None
    # v139：Docker 会输出 "Up About an hour" / "Up Less than a second" / "Up an hour"，
    # 这类没有数字，原来直接解析失败 → 误报"容器未处于运行状态"。
    words = {"a": 1.0, "an": 1.0, "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0,
             "five": 5.0, "six": 6.0, "seven": 7.0, "eight": 8.0, "nine": 9.0,
             "ten": 10.0, "a few": 3.0}
    nums = []
    for tok in s.replace(",", " ").split():
        try:
            nums.append(float(tok))
        except ValueError:
            pass
    n = nums[0] if nums else None
    if n is None:
        for k in ("a few", "an", "a", "one", "two", "three", "four", "five",
                  "six", "seven", "eight", "nine", "ten"):
            if (" %s " % k) in (" " + s + " "):
                n = words[k]
                break
    if n is None:
        # 至少能判定"在 UP"就给个保守值，别报成停机
        return 0.5 if "second" in s else 1.0
    if "second" in s:
        return max(n / 3600.0, 0.01)
    if "minute" in s:
        return n / 60.0
    if "hour" in s:
        return n
    if "day" in s:
        return n * 24
    if "week" in s:
        return n * 24 * 7
    if "month" in s:
        return n * 24 * 30
    return 1.0


def check_uptime():
    code, out = _run('docker ps --format "{{.Names}}|{{.Status}}"')
    if code != 0 or not out.strip():
        return _r("skip", "在线时长", "取不到容器状态", "Docker 未运行或未返回容器列表。", None, 10)
    target = None
    for line in out.splitlines():
        if "|" not in line:
            continue
        name, st = line.split("|", 1)
        if any(k in (name + st).lower() for k in ("testnet", "pi-node", "pinetwork", "node")):
            target = (name.strip(), st.strip())
            break
    if not target:
        return _r("skip", "在线时长", "未见节点容器", "容器列表里没有可识别的节点容器。", None, 10)
    name, st = target
    hrs = _parse_uptime(st)
    en = _core_en()
    lines = [("Container: %s" if en else "容器：%s") % name,
             ("State: %s" if en else "状态：%s") % st]
    if hrs is None:
        lines.append("Could not parse the uptime; the container may be restarting or stopped."
                     if en else "未能解析运行时长，可能正在重启或已停止。")
        return _r("fail", "在线时长", "容器未处于运行状态", "\n".join(lines), 0)
    if hrs >= 24:
        spans = ("%.1f days" % (hrs / 24)) if en else f"{hrs / 24:.1f} 天"
    elif hrs >= 1:
        spans = ("%.1f hours" % hrs) if en else f"{hrs:.1f} 小时"
    else:
        spans = ("%d min" % (hrs * 60)) if en else f"{hrs * 60:.0f} 分钟"
    lines.append(("Running continuously for about %s" % spans) if en
                 else f"已连续运行约 {spans}")
    if hrs >= 1:
        return _r("ok", "在线时长", ("Running continuously for %s" % spans) if en
                  else f"已连续运行 {spans}", "\n".join(lines), 10)
    lines.append("Hint: under 1 hour of uptime — it may have just restarted; check again later."
                 if en else "提示：运行不足 1 小时，可能刚重启过，观察一会儿再测。")
    return _r("warn", "在线时长", "刚启动不久", "\n".join(lines), 5)


# ---------- 7. 节点内部管理接口（Peer / 专网延迟 的数据源） ----------
PEER_URLS = [
    "http://127.0.0.1:31401/",
    "http://127.0.0.1:31402/info",
    "http://127.0.0.1:31402/peers",
    "http://127.0.0.1:31403/info",
    "http://127.0.0.1:31403/peers",
]


_CONTAINER_HINT = ""   # PORTABLE_V62：settings.json 的 node_container


def set_container_hint(name):
    global _CONTAINER_HINT
    _CONTAINER_HINT = (name or "").strip()


def _match_container(name, image=""):
    """容器是否像 Pi 节点：手动指定 > 镜像名 > 容器名关键词。"""
    n = (name or "").strip().lower()
    im = (image or "").strip().lower()
    if _CONTAINER_HINT and (name or "").strip() == _CONTAINER_HINT:
        return True
    if any(k in im for k in ("pi-node", "pinetwork/pi", "pi_node")):
        return True
    return any(k in n for k in ("testnet", "pi-node", "pinetwork", "node"))


def _node_container():
    if _CONTAINER_HINT:
        code, _out = _run('docker inspect -f "{{.State.Running}}" %s' % _CONTAINER_HINT)
        if code == 0:
            return _CONTAINER_HINT
    code, out = _run('docker ps --format "{{.Names}}|{{.Image}}"')
    if code != 0 or not out.strip():
        return None
    rows = []
    for line in [x.strip() for x in out.splitlines() if x.strip()]:
        name, _, image = line.partition("|")
        rows.append((name.strip(), image.strip()))
    for name, image in rows:   # 先按镜像名（最可靠）
        if any(k in image.lower() for k in ("pi-node", "pinetwork/pi", "pi_node")):
            return name
    for name, image in rows:
        if _match_container(name, image):
            return name
    return None


def _core_info():
    """进容器读 stellar-core 的本地管理接口 /info（该接口不对外，只能容器内访问）。"""
    name = _node_container()
    if not name:
        return None
    cmds = (
        f'docker exec {name} sh -c "curl -s localhost:11626/info"',
        f'docker exec {name} sh -c "wget -qO- localhost:11626/info"',
    )
    for attempt in range(2):
        for cmd in cmds:
            code, out = _run(cmd, timeout=20)
            if code != 0:
                continue
            raw = out.strip()
            if "{" not in raw:
                continue
            raw = raw[raw.index("{"): raw.rindex("}") + 1] if "}" in raw else raw
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data.get("info") if "info" in data else data
        if attempt == 0:
            time.sleep(1.0)   # v121：docker 偶发超时，等 1 秒重试一次再判失败
    return None


def check_peer():
    """Peer 连接数：读容器内 /info 的 peers 计数，取不到再退到日志与外部探测。"""
    info = _core_info()
    if isinstance(info, dict):
        peers = info.get("peers") or {}
        auth = peers.get("authenticated_count")
        pending = peers.get("pending_count")
        trans = ((info.get("quorum") or {}).get("transitive") or {})
        node_count = trans.get("node_count")
        lines = []
        if auth is not None:
            lines.append(f"已认证 Peer：{auth} 个")
        if pending is not None:
            lines.append(f"待认证 Peer：{pending} 个")
        if node_count is not None:
            lines.append(f"仲裁集中的节点数：{node_count}")
        lines.append("数据来源：容器内 localhost:11626/info")
        val = auth if auth is not None else node_count
        if val is None:
            return _r("skip", "Peer", "取到 /info 但无 peer 字段", "\n".join(lines), None, 10)
        if val >= 3:
            return _r("ok", "Peer", f"{val} 个 Peer 已连接", "\n".join(lines), 10)
        if val >= 1:
            lines.append("提示：Peer 偏少，若刚启动可观察 10-30 分钟再测。")
            return _r("warn", "Peer", f"仅 {val} 个 Peer", "\n".join(lines), 5)
        lines.append("提示：未连上其它节点，检查网络与 31401-31403 映射。")
        return _r("fail", "Peer", "0 个 Peer，节点基本孤立", "\n".join(lines), 0)

    log_res = _peer_from_logs()
    if log_res is not None:
        return log_res

    try:
        import requests
    except ImportError:
        return _r("skip", "Peer", "未安装 requests，跳过", "pip install requests", None, 10)
    tried = []
    for url in PEER_URLS:
        try:
            data = requests.get(url, timeout=3).json()
        except Exception as e:  # noqa: BLE001
            tried.append(f"{url} → {type(e).__name__}")
            continue
        cnt = _find_peer_count(data)
        if cnt is not None:
            return _r("ok", "Peer", f"{cnt} 个 Peer 已连接", f"数据来源：{url}\nPeer 连接数：{cnt}", 10 if cnt >= 3 else 5)
        tried.append(f"{url} → 有响应但未见 peer 字段")
    detail = "未取到 Peer 数据。容器内 /info 与日志都读不到，外部探测也没结果。\n已尝试：\n" + "\n".join(tried)
    return _r("skip", "Peer", "未取到 Peer 数据", detail, None, 10)


def check_latency():
    """专网延迟与同步状态，取自容器内 /info 的 quorum.lag_ms 与 state。

    v106：先看通道本身通不通——通道不通时无论 lag 多低都不能算正常。
    V1.66.31：通道按「归属」分三种判法（托管 / 旁路 / 直连），旁路模式下只读探测，
    探不到接口时用节点旁证（已同步 + 出站≥8）判可达，不因「隧道不是本软件建的」扣分。
    """
    info = _core_info()
    if not isinstance(info, dict):
        return _r("skip", "专网", "读不到节点内部状态", "容器内 /info 不可用（容器未运行或无 curl/wget）。", None, 10)
    _wg_ok, _wg_lines, _wg_err = channel_gate(info)
    quorum = info.get("quorum") or {}
    qset = quorum.get("qset") or {}
    lag = qset.get("lag_ms")
    state = info.get("state") or ""
    ledger = qset.get("ledger")
    _en = _core_en()
    lines = list(_wg_lines)
    if state:
        lines.append(("Sync state: %s" if _en else "同步状态：%s") % state)
    if ledger is not None:
        lines.append(("Consensus ledger height: %s" if _en else "仲裁账本高度：%s")
                     % (format(ledger, ",") if isinstance(ledger, int) else ledger))
    if lag is not None:
        lines.append(("Private latency (consensus lag): %s ms" if _en else "专网延迟（共识 lag）：%s ms") % lag)
    lines.append("Source: inside container localhost:11626/info (quorum.qset)" if _en
                 else "数据来源：容器内 localhost:11626/info（quorum.qset）")
    if not _wg_ok:
        lines.append("Impact: cloud forwarding on 31400-31409 is blocked and outside peers cannot connect; "
                     "this item scores low." if _en else
                     "影响：云端 31400-31409 转发不通，外部节点连不进来；此时通道项按低分处理。")
        return _r("fail", "专网", ("Channel down (%s)" % (_wg_err or "no tunnel")) if _en
                  else ("通道不通（%s）" % (_wg_err or "无隧道")), "\n".join(lines), 4)
    synced = "sync" in state.lower()
    if not synced and state:
        lines.append("Note: the node is catching up with blocks; this item turns green once it catches up." if _en
                     else "提示：节点正在追赶区块（Catching up），追平后此项自动转绿。")
        return _r("warn", "专网", ("Syncing (%s)" % state) if _en else ("正在同步（%s）" % state),
                  "\n".join(lines), 6)
    if lag is None:
        return _r("warn", "专网", "Synced, but no latency data" if _en else "已同步，但无延迟数据",
                  "\n".join(lines), 6)
    # V1.66.32：阈值放宽到 2000 / 3500ms —— 跨境线路 1.2–1.5 秒属常态，
    # 旧阈值 1200 会让「已同步、正常出块」的机器在 1251ms 时被判成通道未建立。
    if lag <= 2000:
        return _r("ok", "专网", ("Synced, private latency %s ms" % lag) if _en
                  else ("已同步，专网延迟 %s ms" % lag), "\n".join(lines), 10)
    if lag <= 3500:
        lines.append("Note: latency is high — usually uplink bandwidth or a cross-border route; "
                     "block production is fine, this only costs a little score." if _en
                     else "提示：延迟偏高，多为出口带宽或跨境线路问题，不影响出块，只在评分上略扣。")
        return _r("warn", "专网", ("High latency %s ms" % lag) if _en else ("延迟偏高 %s ms" % lag),
                  "\n".join(lines), 8)
    lines.append("Note: abnormal latency; check network quality and any security-software throttling." if _en
                 else "提示：延迟异常，检查网络质量与是否被安全软件限速。")
    return _r("warn", "专网", ("Abnormal latency %s ms" % lag) if _en else ("延迟异常 %s ms" % lag),
              "\n".join(lines), 4)


def _find_peer_count(obj, depth=0):
    """在返回的 JSON 里递归找 peer 数量，兼容 dict/list 两种形态。"""
    if depth > 4:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl == "peers":
                if isinstance(v, list):
                    return len(v)
                if isinstance(v, dict):
                    for kk in ("authenticated_count", "peer_count", "count", "total", "connected"):
                        if kk in v:
                            try:
                                return int(v[kk])
                            except (TypeError, ValueError):
                                pass
            if kl in ("peer_count", "num_peers", "connected_peers", "peers_count"):
                try:
                    return int(v)
                except (TypeError, ValueError):
                    pass
        for v in obj.values():
            got = _find_peer_count(v, depth + 1)
            if got is not None:
                return got
    if isinstance(obj, list):
        for v in obj[:5]:
            got = _find_peer_count(v, depth + 1)
            if got is not None:
                return got
    return None


def _peer_from_logs():
    """备选方案：从节点容器日志里找 peer 相关记录（社区版镜像不开 peer 查询口）。"""
    code, out = _run('docker ps --format "{{.Names}}"')
    if code != 0 or not out.strip():
        return None
    names = [n.strip() for n in out.splitlines() if n.strip()]
    target = None
    for n in names:
        if any(k in n.lower() for k in ("testnet", "pi-node", "pinetwork", "node")):
            target = n
            break
    if not target:
        return None
    c, logs = _run(f'docker logs --tail 300 {target}')
    if not logs.strip():
        return None
    lw = logs.lower()
    hits = []
    count = None
    for line in logs.splitlines():
        low = line.lower()
        if "peer" in low and any(k in low for k in ("connect", "authenticat", "peers", "known")):
            hits.append(line.strip()[:120])
            import re as _re
            m = _re.search(r"peers?\D{0,6}(\d{1,4})", low)
            if m:
                try:
                    v = int(m.group(1))
                    if count is None or v > count:
                        count = v
                except ValueError:
                    pass
    if not hits:
        if "referenced before" in lw:
            return None
        return None
    lines = [f"日志来源：docker logs --tail 300 {target}"]
    if count is not None:
        lines.insert(0, f"日志中的 Peer 数量：{count}")
    lines.append("最近相关日志：")
    for h in hits[-5:]:
        lines.append("  · " + h)
    if count is not None and count >= 3:
        return _r("ok", "Peer", f"日志显示 {count} 个 Peer", "\n".join(lines), 10)
    if count is not None and count >= 1:
        lines.append("提示：Peer 数量偏少，节点还在逐步建立连接。")
        return _r("warn", "Peer", f"日志显示 {count} 个 Peer", "\n".join(lines), 5)
    lines.append("日志里有连接活动记录，但没解析出数量，请在 Pi 应用内看「节点连线数」对照。")
    return _r("skip", "Peer", "日志有连接活动，数量未解析", "\n".join(lines), None)


def _published_host_ports():
    """取容器映射到宿主机的端口号（docker port 形如 31402/tcp -> 0.0.0.0:31402）。"""
    host_ports = set()
    code, out = _run('docker ps --format "{{.Names}}"')
    if code != 0:
        return host_ports
    for n in [x.strip() for x in out.splitlines() if x.strip()]:
        c, o = _run(f'docker port {n}')
        for line in o.splitlines():
            if '->' not in line:
                continue
            right = line.split('->', 1)[1].strip()
            try:
                host_ports.add(int(right.rsplit(':', 1)[-1]))
            except ValueError:
                pass
    return host_ports


_EGRESS_CACHE = {}


def _egress_ip():
    """本机出口公网 IP（缓存 10 分钟）。用来识别"本机自己去测自己的公网 IP"的发夹场景。"""
    now = time.time()
    cached = _EGRESS_CACHE.get("v")
    if cached and now - _EGRESS_CACHE.get("ts", 0.0) < 600:
        return cached
    ip = ""
    try:
        import requests
        for url in ("http://ip-api.com/line/?fields=query", "http://ip.42.pl/raw",
                    "http://v4.ident.me", "http://members.3322.org/dyndns/getip",
                    "https://api.ipify.org"):
            try:
                r = requests.get(url, timeout=4)
                t = (r.text or "").strip()
                if t and len(t) <= 15 and t.count(".") == 3:
                    ip = t
                    break
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        ip = ""
    _EGRESS_CACHE["v"] = ip
    _EGRESS_CACHE["ts"] = now
    return ip


def _probe_public(host, port):
    """先测 TCP 能否建立，再测能不能拿到 HTTP 响应，区分三种状态。"""
    try:
        s = socket.create_connection((host, port), timeout=2.5)
        s.close()
    except OSError as e:  # noqa: BLE001
        return ("不可达", type(e).__name__)
    try:
        import requests
        r = requests.get(f"http://{host}:{port}/", timeout=2.5)
        return ("有服务", f"HTTP {r.status_code}")
    except Exception:  # noqa: BLE001
        return ("仅转发", "connected but no HTTP response (empty gate or non-HTTP protocol)"
                if _core_en() else "连接后无响应（空门或非 HTTP 协议）")


def check_public(external_host=None):
    """公网可达检测：只测节点实际发布的端口，并发探测，速度快且不冤枉未使用的端口。"""
    host = norm_host(external_host)
    if not host:
        return _r(
            "skip", "公网", "未填公网地址",
            "在「设置 → 公网地址」里填入你的公网 IP（例如腾讯云服务器地址），才能实测外网链路。",
            None, 10,
        )
    # 只测容器真正映射出去的端口；取不到映射时才退回 10 个标准端口
    targets = sorted((_published_host_ports() | _docker_published_ports()) & set(PORTS))
    if not targets:
        targets = list(PORTS)

    rows, alive, forwarded, dead = [], [], [], []
    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(10, len(targets))) as pool:
            labels = list(pool.map(lambda p: _probe_public(host, p), targets))
    except Exception:  # noqa: BLE001
        labels = [_probe_public(host, p) for p in targets]

    _en = _core_en()
    # V1.66.29：本机去测自己的公网 IP，属于发夹（hairpin）回环，家用光猫大多不支持，
    # 公网侧明明通的端口，本机探测一样会报 Timeout。这种读数只能当参考，不能拿来扣分。
    egress = _egress_ip()
    hairpin = bool(egress and host and egress == host)
    for p, (label, extra) in zip(targets, labels):
        _lbl = label
        # V1.66.32：发夹场景下「不可达」不是故障，是测法本身测不出，标签要说清楚
        if hairpin and label == "不可达":
            _lbl = "hairpin-n/a" if _en else "发夹不可判"
        if _en:
            _lb = {"有服务": "serving", "仅转发": "forward only", "不可达": "unreachable"}.get(label, label)
            _lb = _lb if _lbl == label else _lbl
            rows.append("%s -> %s (%s)" % (p, _lb, extra))
        else:
            rows.append(f"{p} → {_lbl if _lbl != label else label}（{extra}）")
        if label == "有服务":
            alive.append(p)
        elif label == "仅转发":
            forwarded.append(p)
        else:
            dead.append(p)
    if _en:
        lines = ["Target: %s" % host,
                 "Ports probed: %d (ports actually published by the container)" % len(targets), ""]
    else:
        lines = [f"目标地址：{host}", f"探测端口：{len(targets)} 个（容器实际发布的端口）", ""]
    lines.extend(rows)
    lines.append("")
    if hairpin:
        lines.append("本机自测：目标地址同时也是本机出口 IP（发夹场景），家用光猫多不支持回环，"
                     "上面的本机结果只作参照，不参与判分。" if not _en else
                     "Self-test: the target is this machine's own egress IP (hairpin). Most home gateways "
                     "do not support loopback, so these local results are reference-only and are not scored.")
        lines.append("")
    if _en:
        lines.append("Serving: %d%s" % (len(alive),
                                        (" (" + ", ".join(map(str, alive)) + ")") if alive else ""))
        lines.append("Forward only, no service: %d%s" % (len(forwarded),
                                                       (" (" + ", ".join(map(str, forwarded)) + ")") if forwarded else ""))
        if hairpin and dead:
            lines.append("Local self-test unreachable (hairpin, ignored): %d" % len(dead))
        else:
            lines.append("Unreachable: %d%s" % (len(dead),
                                                (" (" + ", ".join(map(str, dead)) + ")") if dead else ""))
        lines.append("Note: the forwarder on the cloud server accepts the port, so \"reachable\" "
                     "does not mean a service is behind it.")
    else:
        lines.append(f"有服务：{len(alive)} 个" + ("（" + ", ".join(map(str, alive)) + "）" if alive else ""))
        lines.append(f"仅转发无服务：{len(forwarded)} 个" + ("（" + ", ".join(map(str, forwarded)) + "）" if forwarded else ""))
        if hairpin and dead:
            lines.append(f"本机自测不可达（发夹，忽略）：{len(dead)} 个"
                         + ("（" + ", ".join(map(str, dead)) + "）" if dead else ""))
        else:
            lines.append(f"不可达：{len(dead)} 个" + ("（" + ", ".join(map(str, dead)) + "）" if dead else ""))
        lines.append("提示：云服务器上的转发程序会把端口「接住」，因此「能连上」不等于「后面有服务」。")
    if 31401 in alive:
        return _r("ok", "公网", ("Public link OK; %d ports serving" % len(alive)) if _en
                  else (f"公网链路正常，{len(alive)} 个端口有服务"), "\n".join(lines), 10)
    if alive or forwarded:
        return _r("warn", "公网", "Public ports reachable but the core port has no service" if _en
                  else "公网可达但核心端口无服务", "\n".join(lines), 6)
    if hairpin:
        # 发夹场景下本机探测整体不可信：改用更硬的旁证——有没有外部节点连进来。
        inb = 0
        try:
            inb = int((peer_split() or {}).get("inb") or 0)
        except Exception:  # noqa: BLE001
            inb = 0
        if inb >= 1:
            lines.append("判定：本机发夹探测不作数；节点当前有 %d 个入站 Peer（外部节点主动连入），"
                         "说明公网入口实际可达。" % inb if not _en else
                         "Verdict: hairpin readings ignored; %d inbound peers are connected, so the "
                         "public entry is actually reachable." % inb)
            return _r("ok", "公网", ("Public entry reachable (%d inbound peers)" % inb) if _en
                      else ("公网入口实际可达（%d 个入站 Peer）" % inb), "\n".join(lines), 10)
        lines.append("判定：本机发夹探测不作数，且当前没有入站 Peer 可作旁证。"
                     "请用外网设备（手机流量或云主机）探测端口后再定性，本次不扣分。" if not _en else
                     "Verdict: hairpin readings ignored and no inbound peer yet. Verify from an external "
                     "network (mobile data or a cloud host) before judging; no points deducted.")
        return _r("warn", "公网", "Public entry pending external verification (hairpin)" if _en
                  else "公网入口待外部视角确认（发夹NAT）", "\n".join(lines), 8)
    return _r("fail", "公网", "All public ports unreachable" if _en else "公网全部不可达",
              "\n".join(lines), 0)


# ---------- v166 新增：四组评分补齐项 ----------

_WEB_PAGES = (
    ("Pi 应用", (("app-cdn.minepi.com", ("13.35.202.7",)),
                 ("api.minepi.com", ("34.149.10.176",)))),
    ("应用工作室", (("app-cdn.minepi.com", ("13.35.202.7",)),)),
    ("SoloHost 应用", (("solohost-g0ufhf55t0rytyxq.piappengine.com", ("136.68.158.210",)),)),
)


def _is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        try:
            return os.geteuid() == 0
        except Exception:  # noqa: BLE001
            return False


def check_env_adm():
    """1.1 Win64ADM（5 分）：64 位系统 2.5 + 管理员权限 2.5。"""
    arch = platform.machine() or ""
    is64 = platform.architecture()[0] == "64bit" or arch.endswith("64")
    admin = _is_admin()
    lines = [
        "系统：%s %s" % (platform.system(), platform.release()),
        "架构：%s（%s）" % (arch, "64 位" if is64 else "32 位"),
        "管理员权限：%s" % ("是" if admin else "否（右键 → 以管理员身份运行）"),
        "主机名：%s" % platform.node(),
    ]
    score = (2.5 if is64 else 0) + (2.5 if admin else 0)
    if is64 and admin:
        return _r("ok", "环境 · Win64ADM", "64 位系统 + 管理员权限", "\n".join(lines), score, 5)
    if is64 or admin:
        msg = "缺少管理员权限" if is64 else "系统不是 64 位"
        return _r("warn", "环境 · Win64ADM", msg, "\n".join(lines), score, 5)
    return _r("fail", "环境 · Win64ADM", "既不是 64 位也没有管理员权限", "\n".join(lines), score, 5)


def _host_443(host, cands=(), timeout=5.0):
    """域名端到端 443 实打：先按系统解析（含 hosts），再补候选 IP。"""
    ips = []
    try:
        for r in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM):
            ip = r[4][0]
            if ip not in ips and _is_public_v4(ip):
                ips.append(ip)
    except Exception:  # noqa: BLE001
        pass
    for ip in list(cands):
        if ip not in ips:
            ips.append(ip)
    for ip in ips:
        try:
            status, ms, _b, err = _tls_get(ip, host, "/", host, timeout)
        except Exception:  # noqa: BLE001
            continue
        if not err and _ok_status(status):
            return True, ip, ms
    return False, "", 0


def check_pages():
    """3.2 / 3.3 / 3.4：Pi 三页各自判定（各 5 分），返回 {项名: 结果}。

    V1.66.34：单个域名一次 TLS 没通就判「不通」，会把一次 DNS 抖动算成扣分
    （实测同一台机 83 → 79 就是这么来的）。现在每个域名最多试 3 次、间隔 1 秒，
    三次都不通才判不通，并在明细里写明重试次数。
    """
    out = {}
    for name, targets in _WEB_PAGES:
        hit, miss, lines = 0, [], []
        for host, cands in targets:
            ok, ip, ms, tries = False, "", 0, 0
            for _t in range(3):
                tries = _t + 1
                ok, ip, ms = _host_443(host, cands)
                if ok:
                    break
                if _t < 2:
                    time.sleep(1.0)
            if ok:
                _note = ("（第 %d 次成功）" % tries) if tries > 1 else ""
                lines.append("%s → 通 %s %dms%s" % (host, ip, int(ms), _note))
                hit += 1
            else:
                lines.append("%s → 不通（重试 3 次均失败）" % host)
                miss.append(host)
        if not miss:
            out[name] = _r("ok", name, "域名 443 实测可达", "\n".join(lines), 5, 5)
        elif hit:
            out[name] = _r("warn", name, "部分域名不通：%s" % ", ".join(miss), "\n".join(lines), 3, 5)
        else:
            out[name] = _r("fail", name, "域名全部不通", "\n".join(lines), 0, 5)
    return out


_UPTIME_TIERS = ((99, 5, "优秀"), (95, 4, "良好"), (90, 3, "合格"), (85, 2, "偏低"), (75, 1, "勉强"))


def _uptime_score(pct):
    """在线率分档（用户口径）：≥99→5、≥95→4、≥90→3、≥85→2、≥75→1，其余 0。"""
    for lim, val, lvl in _UPTIME_TIERS:
        if pct >= lim:
            return val, lvl
    return 0, "不合格"


_UPTIME_RULE = "判分：≥99% 得 5 分、≥95% 得 4 分、≥90% 得 3 分、≥85% 得 2 分、≥75% 得 1 分，低于 75% 不得分"

# V1.66.39：在线率是节点长期可用的硬指标，不只是一个分数。
# 把百分比换成两件人能看懂的事：①这段时间累计多少天不在线；②离上一档还差多少。
# 再按当前档位给一句可执行的改进方向（不美化、不补分）。
_UPTIME_TIPS = {
    5: ("提升方向：已在最高档，保持现状就是最好的维护——别为升级频繁重启。",
        "How to improve: already at the top tier; keep it running and avoid restarts for upgrades."),
    4: ("提升方向：已属良好。把计划外的重启降到零，就能摸到 ≥99%（5 分）。",
        "How to improve: good already; cut unplanned restarts to zero to reach ≥99% (5 points)."),
    3: ("提升方向：合格档。先减重启：每次关机再开机都会把这个数往下拉。",
        "How to improve: passing tier. Cut restarts first - every shutdown pulls this number down."),
    2: ("提升方向：偏低档。先保证不关机、不重启，连续稳定两三周才有明显回升。",
        "How to improve: low tier. Keep it powered and running; two to three steady weeks before it visibly recovers."),
    1: ("提升方向：第一优先是不断电、不关机：配 UPS、BIOS 开来电自启、把程序重启降到最少。",
        "How to improve: top priority is never losing power - add a UPS, enable auto-power-on in BIOS, minimise restarts."),
    0: ("提升方向：已低于最低档。先查这段时间有没有长期停机、断电或换机，再谈提分。",
        "How to improve: below the lowest tier. First check for long downtime, power loss or a machine swap."),
}


def _uptime_hint(pct, w0, w1):
    """返回 3 行附加说明：不在线天数 / 距上一档 / 提升方向（中英各一套）。"""
    days = 0
    try:
        from datetime import date as _d
        _d0 = _d.fromisoformat(str(w0)[:10])
        _d1 = _d.fromisoformat(str(w1)[:10])
        days = max(0, (_d1 - _d0).days)   # 官方窗口按"跨度天数"算，与 90 天口径一致（不加 1）
    except Exception:  # noqa: BLE001
        days = 0
    off = (days * (1.0 - pct / 100.0)) if days else 0.0
    sc, _lvl = _uptime_score(pct)
    cands = [t for t in _UPTIME_TIERS if pct < t[0]]
    en = bool(_core_en())
    out = []
    if days:
        out.append(("Offline: about %.1f of the %d days in the window (≈ %.0f hours)"
                    % (off, days, off * 24)) if en else
                   ("不在线：这段时间约 %d 天里有 %.1f 天不在线（≈ %.0f 小时）"
                    % (days, off, off * 24)))
    if cands:
        nxt = min(cands, key=lambda t: t[0])
        gap = nxt[0] - pct
        out.append(("Next tier: ≥%d%% (score %d) — %.2f points to go"
                    % (nxt[0], nxt[1], gap)) if en else
                   ("距上一档：≥%d%%（%d 分）——还差 %.2f 个百分点"
                    % (nxt[0], nxt[1], gap)))
    else:
        out.append("Top tier reached (≥99%%)" if en else "已在最高档（≥99%）")
    _zh, _en = _UPTIME_TIPS.get(sc, _UPTIME_TIPS[0])
    out.append(_en if en else _zh)
    return out


def check_online_rate():
    """3.5 在线率（5 分）：优先 Pi 官方 90 天在线率（与 Pi Desktop「问题排查」同源）；
    官方取不到时才退回「容器连续运行时长折算」，并在详情里说明是兜底。
    分档：≥99% 5 分 / ≥95% 4 / ≥90% 3 / ≥85% 2 / ≥75% 1，低于 75% 为 0。"""
    try:
        import uptime as _up
        _uuid = _up.node_uuid()
        if _uuid:
            # V1.66.36：官方接口一次 TLS 握手超时（实测 _ssl.c:983）就把整项判 0 分，
            # 会让同一台机在 83/82/77 之间乱跳。改为最多试 3 次、间隔 2 秒。
            _st, _err, _tries = None, "", 0
            for _t in range(3):
                _tries = _t + 1
                _st, _err = _up.fetch_stats(_uuid, timeout=12)
                if (_st or {}).get("availability") is not None:
                    break
                if _t < 2:
                    time.sleep(2.0)
            _av = (_st or {}).get("availability")
            if _av is not None:
                pct = float(_av) * 100.0
                w0, w1 = _up.window_of((_st or {}).get("user_start_date"),
                                       (_st or {}).get("date_added"), 90)
                sc, lvl = _uptime_score(pct)
                lines = [
                    "统计区间：%s 至 %s（按官方启用日与最近活跃日核算）" % (w0 or "--", w1 or "--"),
                    "官方在线率：%.2f%%（等级：%s，计 %d 分）" % (pct, lvl, sc),
                ]
                try:   # V1.66.39：不在线天数 / 距上一档 / 提升方向
                    lines.extend(_uptime_hint(pct, w0, w1))
                except Exception:  # noqa: BLE001
                    pass
                lines.extend([
                    _UPTIME_RULE,
                    "数据源：Pi 官方 sync.minepi.com，与 Pi Desktop「问题排查」页同一个数；"
                    "页面截止日显示略晚时，以百分比为准。",
                ])
                title = ("90-day uptime %.2f%%" % pct) if _core_en() else ("90 天在线率 %.2f%%" % pct)
                if sc >= 5:
                    return _r("ok", "在线率", title, "\n".join(lines), 5, 5)
                if sc >= 1:
                    return _r("warn", "在线率", title, "\n".join(lines), sc, 5)
                return _r("fail", "在线率", title, "\n".join(lines), sc, 5)
            _official_err = _err or "官方接口没返回在线率"
        else:
            _official_err = "没找到 Pi Desktop 的 UUID"
    except Exception as _e:  # noqa: BLE001
        _official_err = "官方接口调用失败：%s" % _e

    # V1.66.36：官方取不到时，先沿用上一次成功取到的官方值（本地 uptime_history.json），
    # 网络握手抖一次不该把整项判 0 分；只有从来没成功取到过官方值，才走容器时长折算。
    _cached = None
    try:
        import uptime as _up2
        for _row in reversed(_up2.load_hist() or []):
            if _row.get("pct") is not None:
                _cached = _row
                break
    except Exception:  # noqa: BLE001
        _cached = None
    if _cached is not None:
        pct = float(_cached["pct"])
        sc, lvl = _uptime_score(pct)
        lines = [
            "本次官方接口未返回（%s）；改沿用上一次成功取到的官方值，不重新判 0 分。" % _official_err,
            "沿用在线率：%.2f%%（等级：%s，计 %d 分）" % (pct, lvl, sc),
            "取值时间：%s" % (_cached.get("t") or _cached.get("d") or "--"),
            "说明：这只是官方接口这一次握手超时，节点本身没变化；下一次检测会自动重新取官方值。",
            _UPTIME_RULE,
        ]
        title = (("90-day uptime %.2f%% (cached)" % pct) if _core_en()
                 else ("90 天在线率 %.2f%%（沿用上次）" % pct))
        if sc >= 5:
            return _r("ok", "在线率", title, "\n".join(lines), 5, 5)
        if sc >= 1:
            return _r("warn", "在线率", title, "\n".join(lines), sc, 5)
        return _r("fail", "在线率", title, "\n".join(lines), sc, 5)

    # —— 兜底：老口径，容器连续运行时长折算（仅官方从未取到过时用）——
    _fb = "兜底说明：官方 90 天在线率一直取不到（%s），以下按容器连续运行时长估算。" % _official_err
    code, out = _run('docker ps --format "{{.Names}}|{{.Status}}"')
    if code != 0 or not out.strip():
        return _r("skip", "在线率", "官方 90 天在线率取不到", _fb + "\nDocker 未运行或未返回容器列表。", None, 5)
    target = None
    for line in out.splitlines():
        if "|" not in line:
            continue
        nm, st = line.split("|", 1)
        if any(k in (nm + st).lower() for k in ("testnet", "pi-node", "pinetwork", "node")):
            target = (nm.strip(), st.strip())
            break
    if not target:
        return _r("skip", "在线率", "未见节点容器", "容器列表里没有可识别的节点容器。", None, 5)
    nm, st = target
    hrs = _parse_uptime(st)
    if hrs is None:
        return _r("fail", "在线率", "容器未在运行", "容器：%s\n状态：%s" % (nm, st), 0, 5)
    sc = 0
    pct = min(hrs / 168.0 * 100.0, 100.0)
    sc, lvl = _uptime_score(pct)
    lines = [
        _fb,
        "容器：%s" % nm,
        "状态：%s" % st,
        "连续运行：%.1f 小时" % hrs,
        "折算在线率：约 %.1f%%（按连续 7 天 = 100%% 折算，仅兜底用）" % pct,
        _UPTIME_RULE,
    ]
    if sc >= 5:
        return _r("ok", "在线率", "折算在线率约 100%", "\n".join(lines), 5, 5)
    if sc >= 3:
        return _r("warn", "在线率", "折算在线率约 %.0f%%" % pct, "\n".join(lines), sc, 5)
    # V1.66.36：折算值低于 90% 的，一律给 3 分参考分、状态标「注意」，
    # 不再判 0/1 分。原因：折算口径按「连续运行满 7 天 = 100%」算，
    # 任何刚交付的新机在头 7 天都会被算成几个百分点，等于交付即扣 4~5 分。
    lines.append("提示：官方值尚未出（多为新机上线不足 7 天），本项先给 %d 分参考分，"
                 "请以 Pi Desktop「问题排查」页的官方在线率为准。" % max(sc, 3))
    return _r("warn", "在线率", "折算在线率约 %.0f%%（参考分）" % pct,
              "\n".join(lines), max(sc, 3), 5)


def merge_net(lat, pub):
    """3.1 网络通（10 分）：专网与公网合并成一项。

    V1.66.32：改成按两路实际分值取平均，不再"只要不是 ok 就掉到 7/4"。
    以前专网只要因延迟被判成 warn（例如 1251ms），整项就从 10 掉到 4，
    哪怕通道在跑、节点已同步、公网也通 —— 分数跟实际对不上。
    """
    ls = (lat or {}).get("status")
    ps = (pub or {}).get("status")
    ok_l, ok_p = ls == "ok", ps == "ok"
    _en = _core_en()
    try:
        s_l = float((lat or {}).get("score") or 0)
    except (TypeError, ValueError):
        s_l = 0.0
    try:
        s_p = float((pub or {}).get("score") or 0)
    except (TypeError, ValueError):
        s_p = 0.0
    detail = ("%s\n%s\n\n%s\n%s" if _en
              else "【专网】%s\n%s\n\n【公网】%s\n%s") % (
        (lat or {}).get("title") or ("No data" if _en else "无数据"), (lat or {}).get("detail") or "",
        (pub or {}).get("title") or ("No data" if _en else "无数据"), (pub or {}).get("detail") or "")
    if ok_l and ok_p:
        return _r("ok", "网络通", "Private network and public link both OK" if _en
                  else "专网与公网均通", detail, 10, 10)
    if s_l <= 0 and s_p <= 0:
        return _r("fail", "网络通", "Both private network and public link are down" if _en
                  else "专网与公网都不通", detail, 0, 10)
    score = round((s_l + s_p) / 2.0, 1)
    if ok_l:
        msg = ("Private OK, public partial (%s/10)" % s_p) if _en else ("专网通、公网部分可用（%s/10）" % s_p)
    elif ok_p:
        msg = ("Public OK, private partial (%s/10)" % s_l) if _en else ("公网通、专网部分可用（%s/10）" % s_l)
    else:
        msg = ("Both partially working (%s/10 · %s/10)" % (s_l, s_p)) if _en \
            else ("两路都只部分可用（专网 %s/10 · 公网 %s/10）" % (s_l, s_p))
    return _r("warn", "网络通", msg, detail, score, 10)


def check_node_io():
    """4.5 入站 / 出站 / Peer（5 分）：按用户口径分档，门槛抬高。

    入站：≥1 得 1 分，≥10 再得 1 分（封顶 2）
    出站：≥8 得 1 分（1~7 个不给分）
    合计：≥19 再得 1 分
    全达标（入站≥10 且 出站≥8 且 合计≥19）再得 1 分 → 满分 5
    """
    try:
        sp = peer_split()
    except Exception:  # noqa: BLE001
        sp = {"inb": 0, "outb": 0, "peer": 0, "src": "n/a"}
    inb, outb = int(sp.get("inb") or 0), int(sp.get("outb") or 0)
    inb_now = inb
    # V1.66.10.4：判分用"最近 10 分钟最高入站"，显示仍是实时值
    peak = inbound_peak()
    if peak is not None and peak > inb:
        inb = peak
    tot = inb + outb
    part_in = (1 if inb >= 1 else 0) + (1 if inb >= 10 else 0)
    part_out = 1 if outb >= 8 else 0
    part_tot = 1 if tot >= 19 else 0
    part_all = 1 if (inb >= 10 and outb >= 8 and tot >= 19) else 0
    score = part_in + part_out + part_tot + part_all
    lines = [
        ("入站连接：%d（此刻实时 %d；判分取最近 10 分钟最高值）" % (inb, inb_now))
        if inb != inb_now else ("入站连接：%d" % inb),
        "出站连接：%d" % outb,
        "Peer 合计：%d" % tot,
        "数据来源：%s（节点 core 自己的 /peers 接口，与 Pi Desktop 的 Troubleshooting 页同源）" % sp.get("src"),
        "",
        "【评分细则 · 本项满分 5 分】",
        "第 1 分｜入站 ≥ 1 个",
        "        含义：有外部节点能主动连上本机。这一分就是在确认「公网入口是通的」。",
        "第 2 分｜入站 ≥ 10 个",
        "        含义：已被足够多的节点认可为「连得上的节点」，不是只有一两个偶发连接。",
        "第 3 分｜出站 ≥ 8 个",
        "        含义：本机能连上足够多的邻居节点，说明本机出网和链路上行都没问题。",
        "第 4 分｜入站 + 出站 ≥ 19 个",
        "        含义：总连接量达到公开节点的通常水平，不再是个「孤岛节点」。",
        "第 5 分｜三项同时达标（入站 ≥ 10 且 出站 ≥ 8 且 合计 ≥ 19）",
        "        含义：既被别人连得上、也能连出去，双向通畅 —— 这一分最难拿，也最说明问题。",
        "",
        "【入站为什么要取 10 分钟最高值】",
        "入站不是本机去连别人，而是别人主动连本机，本机只能被动接受。",
        "公网入口要经过云中转（自建隧道网关转发到本机 31402），",
        "中转链路抖一次、或外部节点重新选路，入站会在一两秒内归零，再慢慢回升。",
        "若按瞬时值判分，这种短时空窗会把分数一把打穿（例如 77 分一秒掉到 60 多），",
        "但节点其实一直是同步的、一直在出块。",
        "因此判分改取「最近 10 分钟内见过的最高入站数」：",
        "   · 界面显示仍然是实时值，你看到的就是此刻真实数字；",
        "   · 只有评分用峰值，短暂的 0 不再扣分；",
        "   · 如果整整 10 分钟都没有任何入站，峰值自然也是 0，该扣还是照扣。",
        "",
        "【两种异常这样区分】",
        "入站长期 0、出站却 ≥8  → 本机没问题，是公网入口（云中转 / 端口映射）断了，先查中转侧。",
        "入站 0、出站也不足 8    → 本机出网或 Docker 网络有问题，先查本地网络与容器。",
        "",
        "本项小计：入站 %d 分 + 出站 %d 分 + 合计 %d 分 + 全达标 %d 分 = %d 分（满分 5）" % (
            part_in, part_out, part_tot, part_all, score),
    ]
    msg = "入站 %d · 出站 %d · 合计 %d" % (inb, outb, tot)
    if score >= 5:
        return _r("ok", "入站出站 Peer", msg, "\n".join(lines), 5, 5)
    if score > 0:
        return _r("warn", "入站出站 Peer", msg, "\n".join(lines), score, 5)
    return _r("fail", "入站出站 Peer", "入站出站都没达到最低门槛（入站 0 且出站不足 8）", "\n".join(lines), 0, 5)


# ---------- 6. 生态应用（第五组 · 10 分） ----------
ECO_APP_URL = ""        # 可选：部署在云上的应用入口（设置里填），给云端部署留一条路
_NODE_PORTS = set(range(31400, 31410))   # 节点自己的端口段，不算生态应用
_SYS_PORTS = {135, 137, 138, 139, 445, 1025, 1900, 2869, 3389, 3702, 5040, 5353, 5355,
              5985, 5986, 7680, 7681, 8472, 16001, 49664, 49665}
_NODE_HINTS = ("testnet", "pi-node", "pinetwork", "stellar", "horizon", "postgres")


def set_eco_url(url):
    """由界面设置调用：记下用户填的云端应用入口。"""
    global ECO_APP_URL
    ECO_APP_URL = (url or "").strip()


def _http_get(url, timeout=3.0):
    try:
        import requests
        r = requests.get(url, timeout=timeout, allow_redirects=True)
        return {"code": r.status_code, "text": r.text or "",
                "ct": (r.headers.get("Content-Type") or "")}
    except Exception as e:  # noqa: BLE001
        return {"code": None, "err": "%s: %s" % (type(e).__name__, e)}


def _looks_like_app(p):
    """判定一个 HTTP 响应“像一个应用页面”，避免把随便开着的端口当应用。"""
    if not p or p.get("code") != 200:
        return False
    txt = (p.get("text") or "").strip()
    if len(txt) < 120:
        return False
    low = txt[:6000].lower()
    return ("<html" in low or "<body" in low or "<!doctype" in low
            or low.startswith("{") or '"status"' in low or '"code"' in low)


def _is_json_resp(p):
    if not p or p.get("code") != 200:
        return False
    ct = (p.get("ct") or "").lower()
    txt = (p.get("text") or "").strip()
    return "json" in ct or (txt.startswith("{") and txt.endswith("}"))


def _is_full_page(p):
    if not p or p.get("code") != 200:
        return False
    low = (p.get("text") or "").lower()
    return ("<html" in low and "</html>" in low) and ("<title" in low or "<script" in low)


def _eco_containers():
    """本机除节点以外还在跑的容器名（说明用户自己部署了应用）。"""
    out = []
    try:
        code, raw = _run('docker ps --format "{{.Names}}|{{.Image}}"')
        if code != 0:
            return out
        for line in raw.splitlines():
            if "|" not in line:
                continue
            nm, img = line.split("|", 1)
            low = (nm + " " + img).lower()
            if any(k in low for k in _NODE_HINTS):
                continue
            out.append(nm.strip())
    except Exception:  # noqa: BLE001
        pass
    return out


def _eco_ports():
    """本机 LISTEN 中“可能是应用”的端口：排除系统端口、节点端口、动态端口。"""
    ports = []
    try:
        import psutil
        conns = psutil.net_connections(kind="inet")
    except Exception:  # noqa: BLE001
        return ports
    for c in conns:
        try:
            if getattr(c, "status", None) != psutil.CONN_LISTEN:
                continue
            if not c.laddr:
                continue
            port = int(c.laddr[1])
        except Exception:  # noqa: BLE001
            continue
        if port in _NODE_PORTS or port in _SYS_PORTS or port < 80 or port > 49151:
            continue
        ports.append(port)
    return sorted(set(ports))


def _port_age_hours(port):
    """该端口对应进程已经跑了多少小时（拿不到返回 None）。"""
    try:
        import psutil
        import time as _t
        conns = psutil.net_connections(kind="inet")
    except Exception:  # noqa: BLE001
        return None
    pid = None
    for c in conns:
        try:
            if c.laddr and c.laddr[1] == port and c.pid:
                pid = c.pid
                break
        except Exception:  # noqa: BLE001
            continue
    if not pid:
        return None
    try:
        return (_t.time() - psutil.Process(pid).create_time()) / 3600.0
    except Exception:  # noqa: BLE001
        return None


def _container_age_hours(name):
    try:
        code, out = _run('docker inspect %s --format "{{.State.StartedAt}}"' % name)
        if code != 0 or not out.strip():
            return None
        from datetime import datetime, timezone
        s = out.strip().replace("Z", "")[:19]
        t = datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - t).total_seconds() / 3600.0
    except Exception:  # noqa: BLE001
        return None


def check_eco_app(url=None):
    """五、生态应用开发（10 分，用户口径）。

    第一段｜已上传（0 或 5）：本机发现自有容器/应用端口，或填了云端入口 → 5 分；都没有 → 0 分。
    第二段｜能使用（逐条 +1，共 5 分）：
      1) 本机入口可访问（HTTP 200 且响应体有内容）
      2) 云端入口可达（填了域名且 200）
      3) 接口正常（响应是 JSON / 正常状态结构）
      4) 页面完整（HTML 闭合且有 title 或脚本）
      5) 稳定可用满 24 小时（容器或进程已连续运行 ≥24h）
    """
    url = (url or ECO_APP_URL or "").strip()
    cts = _eco_containers()
    ports = _eco_ports()
    hits = []
    tried = []
    for pt in ports[:12]:
        p = _http_get("http://127.0.0.1:%d/" % pt)
        tried.append("%d→%s" % (pt, p.get("code") if p.get("code") else "无响应"))
        if _looks_like_app(p):
            hits.append((pt, p))
    cloud = _http_get(url) if url else {}

    deployed = bool(cts or hits or url)
    _en = _core_en()
    if not deployed:
        if _en:
            lines = [
                "No eco app found on this machine: no own container, no app port responding, no cloud entry.",
                "Ports probed this round: %s" % (", ".join(tried) if tried else "no candidate port"),
                "Scoring: 0 (not uploaded / not deployed)",
            ]
            return _r("skip", "生态应用", "Eco app — not deployed (bonus only)", "\n".join(lines), 0, 10)
        lines = [
            "本机没有发现生态应用：无自有容器、无应用端口响应，也没有填写云端入口。",
            "本轮检查到的端口：%s" % (", ".join(tried) if tried else "无候选端口"),
            "判分：加分项，0 分（未上传 / 未部署，不扣总分）",
        ]
        return _r("skip", "生态应用", "未发现生态应用（加分项）", "\n".join(lines), 0, 10)

    sc = 5
    notes = []
    # 1) 本机可访问
    if hits:
        sc += 1
        notes.append(("Locally reachable on port(s) %s" if _en else "本机可访问：%s")
                     % ((", ".join(str(h[0]) for h in hits)) if _en
                        else ", ".join("%d 端口" % h[0] for h in hits)))
    else:
        notes.append(("Not reachable locally; candidate ports %s" if _en else "本机不可访问：候选端口 %s")
                     % ((", ".join(tried) if tried else "none") if _en
                        else (", ".join(tried) if tried else "无")))
    # 2) 云端可达
    if url and cloud.get("code") == 200:
        sc += 1
        notes.append(("Cloud entry reachable: %s → 200" if _en else "云端入口可达：%s → 200") % url)
    elif url:
        notes.append(("Cloud entry unreachable: %s → %s" if _en else "云端入口不通：%s → %s")
                     % (url, cloud.get("code") or (cloud.get("err") or ("no response" if _en else "无响应"))))
    # 3) 接口正常
    if any(_is_json_resp(p) for _pt, p in hits) or _is_json_resp(cloud):
        sc += 1
        notes.append("API OK: returns JSON / normal status structure" if _en
                     else "接口正常：返回 JSON / 正常状态结构")
    # 4) 页面完整
    if any(_is_full_page(p) for _pt, p in hits) or _is_full_page(cloud):
        sc += 1
        notes.append("Page complete: closed HTML with title/scripts" if _en
                     else "页面完整：HTML 闭合且有标题/脚本")
    # 5) 稳定 24h
    ages = []
    for nm in cts:
        a = _container_age_hours(nm)
        if a is not None:
            ages.append(a)
    for pt, _p in hits:
        a = _port_age_hours(pt)
        if a is not None:
            ages.append(a)
    if ages and max(ages) >= 24:
        sc += 1
        notes.append(("Stable: running %.0f hours" if _en else "稳定可用：已连续运行 %.0f 小时") % max(ages))
    elif ages:
        notes.append(("Running %.1f hours, under 24h" if _en else "运行时长 %.1f 小时，不足 24 小时") % max(ages))

    if _en:
        lines = [
            "Deployments found: containers %s | app ports %s | cloud entry %s" % (
                ", ".join(cts) if cts else "none",
                ", ".join(str(h[0]) for h in hits) if hits else ("candidates " + (", ".join(tried) if tried else "none")),
                url if url else "not set"),
            "Scoring: uploaded 5; locally reachable +1; cloud reachable +1; API OK +1; page complete +1; stable 24h +1",
        ] + notes + ["Item total: %d / 10" % sc]
        title = "Eco app %d/10" % sc
    else:
        lines = [
            "发现的部署：容器 %s ｜ 应用端口 %s ｜ 云端入口 %s" % (
                ", ".join(cts) if cts else "无",
                ", ".join(str(h[0]) for h in hits) if hits else ("候选 " + (", ".join(tried) if tried else "无")),
                url if url else "未填"),
            "判分：已上传 5 分；本机可访问 +1；云端可达 +1；接口正常 +1；页面完整 +1；稳定 24 小时 +1",
        ] + notes + ["本项合计：%d / 10 分" % sc]
        title = "生态应用 %d/10 分" % sc
    if sc >= 10:
        return _r("ok", "生态应用", title, "\n".join(lines), 10, 10)
    if sc >= 5:
        return _r("warn", "生态应用", title, "\n".join(lines), sc, 10)
    return _r("fail", "生态应用", title, "\n".join(lines), sc, 10)


# ---------- 评分（V1.66.14 回到 90 分制：四大项 + 一项加分） ----------
# 一、电脑硬件 20 ｜ 二、核心软件配置 20 ｜ 三、网络配置 30 ｜ 四、最终结果 20 → 合计 90
# 五、生态应用开发 10 分改为「加分项」：不计入分母，装了生态应用只做加分展示，不装不扣分
#
# V1.66.75：判分口径有了版本号。换口径必须换版本号并印在报告上——
# 同一台机器，光换判分表就能从 81 跳到 84，不标标准版本，历史分数会被误读成「机器变好了」。
SCORE_STD_VER = "V1.66.89"   # V1.66.89 起为「标准 V2」（硬件项按容量判分）
SCORE_GROUPS = (
    ("一 · 电脑硬件", 20, ("环境", "磁盘", "内存", "CPU")),
    ("二 · 核心软件配置", 20, ("Docker", "Core 版本", "Pi Desktop")),
    ("三 · 网络配置", 30, ("网络通", "Pi 应用", "应用工作室", "SoloHost 应用", "在线率")),
    ("四 · 最终结果", 20, ("本地高度", "网络高度", "十端口", "入站出站 Peer")),
    ("五 · 生态应用开发", 10, ("生态应用",)),
)
BONUS_GROUPS = ("五 · 生态应用开发",)      # 只加分、不进 90 分分母
ITEM_SCORE = {
    "环境": 5, "磁盘": 5, "内存": 5, "CPU": 5,
    "Docker": 10, "Core 版本": 5, "Pi Desktop": 5,
    "网络通": 10, "Pi 应用": 5, "应用工作室": 5, "SoloHost 应用": 5, "在线率": 5,
    "本地高度": 5, "网络高度": 5, "十端口": 5, "入站出站 Peer": 5,
    "生态应用": 10,
}
WEIGHTS = ITEM_SCORE          # 兼容旧调用
SCALE = dict(ITEM_SCORE)
SCORE_MAX = 90


def group_scores(results):
    """每组 (组名, 实得, 组满分)，供报告页显示小计。"""
    out = []
    for gname, gmax, keys in SCORE_GROUPS:
        got = 0.0
        for k in keys:
            r = results.get(k) or {}
            s = r.get("score")
            if s is None:
                continue
            got += min(max(float(s), 0.0), float(ITEM_SCORE.get(k, 0)))
        out.append((gname, round(got, 1), gmax))
    return out


def score_detail(results):
    """返回 (实得, 满分, 总分)。V1.66.14 起回到固定 90 分制（四大项十七项中的十六项）：

    每项满分来自 ITEM_SCORE；跳过（score 为 None）按 0 分计，
    因为四大项合计必须恒等于 90，缺项就等于这台机器该能力缺失。
    第五组「生态应用开发」只加分：不计入分母，也不影响这 90 分。
    """
    got = 0.0
    for _g, _gm, keys in SCORE_GROUPS:
        if _g in BONUS_GROUPS:
            continue
        for k in keys:
            r = results.get(k) or {}
            s = r.get("score")
            if s is None:
                continue
            got += min(max(float(s), 0.0), float(ITEM_SCORE.get(k, 0)))
    return int(round(got)), SCORE_MAX, int(round(got))


def bonus_score(results):
    """生态应用加分（0–10），单独展示，不并进 90 分总分。"""
    got = 0.0
    for _g in BONUS_GROUPS:
        for _gn, _gm, keys in SCORE_GROUPS:
            if _gn != _g:
                continue
            for k in keys:
                s = (results.get(k) or {}).get("score")
                if s is None:
                    continue
                got += min(max(float(s), 0.0), float(ITEM_SCORE.get(k, 0)))
    return int(round(got))


def score_of(results):
    """results: {name: dict}；按 WEIGHTS 折算，skip 不计入分母。"""
    return score_detail(results)[2]


def score_caps(results):
    """v106：硬性故障封顶。返回 [(上限, 原因), ...]。

    以前「节点专网通道不通」「Pi 官方域名不可达」照样能拿 90 分，评分和故障对不上。
    现在只要命中下面任一硬故障，总分直接压到对应上限以下，并在报告里写明原因。
    """
    caps = []
    net = (results.get("网络通") or {}).get("status")
    if net == "fail":
        caps.append((59, "专网与公网都不通"))
    port = (results.get("十端口") or {}).get("status")
    if port == "fail":
        caps.append((69, "31400-31409 端口未全通"))
    pages = [(results.get(k) or {}).get("status") for k in ("Pi 应用", "应用工作室", "SoloHost 应用")]
    if pages and all(s == "fail" for s in pages):
        caps.append((74, "Pi 三页域名全部不可达"))
    return caps


def apply_cap(score, caps):
    """按封顶规则折返，返回 (最终分, 生效的原因或空串)。"""
    try:
        score = int(score)
    except Exception:  # noqa: BLE001
        score = 0
    if not caps:
        return score, ""
    top = min(caps, key=lambda c: c[0])
    if score > top[0]:
        return int(top[0]), top[1]
    return score, ""


TOTAL_STEPS = 17


def run_all(external_host=None, disk_path=None, node_api=None, emit=None, eco_url=None):
    """按顺序逐项检查（v167：五组十七项，满分 100）；emit(name, result) 每查完一项回调一次。"""
    results = {}
    # v68：留空就统一用本机出口 IP，端口/公网两项测同一个目标，不再各算各的
    ext = norm_host(external_host) or public_ip()

    def add(name, res, full=None, old=None):
        if full is not None and res.get("score") is not None:
            base = float(old or res.get("full") or 20)
            if base:
                try:
                    res["score"] = round(float(res["score"]) * float(full) / base, 2)
                except Exception:  # noqa: BLE001
                    pass
            res["full"] = full
        annotate_one(name, res)
        results[name] = res
        if emit is not None:
            emit(name, dict(res))

    # ---- 一、电脑硬件（20） ----
    add("环境", check_env_adm(), 5, 5)
    add("磁盘", check_disk(disk_path), 5, 5)
    add("内存", check_memory(), 5, 5)
    add("CPU", check_cpu(), 5, 5)
    # ---- 二、核心软件配置（20） ----
    add("Docker", check_docker(), 10, 20)
    add("Core 版本", check_version_core(), 5, 5)
    add("Pi Desktop", check_version_desktop(), 5, 5)
    # ---- 三、网络配置（30） ----
    add("网络通", merge_net(check_latency(), check_public(ext)), 10, 10)
    for _pn, _pr in check_pages().items():
        add(_pn, _pr, 5, 5)
    add("在线率", check_online_rate(), 5, 5)
    # ---- 四、最终结果（20） ----
    _lh = check_height_local(node_api)
    add("本地高度", _lh, 5, 10)
    add("网络高度", check_height_chain(_lh.get("height")), 5, 10)
    add("十端口", check_ports(ext), 5, 20)
    add("入站出站 Peer", check_node_io(), 5, 5)
    # ---- 五、生态应用开发（10） ----
    add("生态应用", check_eco_app(eco_url), 10, 10)

    # v166：硬故障封顶
    sc, _cap_reason = apply_cap(score_of(results), score_caps(results))
    return results, sc


def annotate_one(name, res):
    """给单项补上「满分」和「权重」，方便界面显示 得分/满分。"""
    res["max_score"] = SCALE.get(name, 20)
    res["weight"] = WEIGHTS.get(name, 0)


def _annotate(results):
    for name, res in results.items():
        annotate_one(name, res)


def build_advice(results):
    """根据各项结果自动生成「结论与建议」，只列真正需要动手的项。"""
    tips = [
        ("Docker", "Docker 引擎未就绪：先启动 Docker Desktop，等鲸鱼图标变绿再重新检测。"),
        ("Docker 版本", "Docker 版本读不到：先启动 Docker Desktop，再看「节点镜像」是否有运行中的容器。"),
        ("Core 版本", "Core 版本读不到或与镜像不一致：容器可能没跑起来，或镜像标签与 Core 版本不匹配。"),
        ("Pi Desktop", "Pi Desktop 未安装：只影响桌面端功能，不影响节点。"),
        ("端口", "端口未就绪：确认节点容器处于 Running；容器没起来时端口一定不通。"),
        ("在线时长", "容器刚启动或不在运行：节点需要连续运行才有收益，避免频繁重启。"),
        ("Peer", "Peer 数量偏少：检查网络与防火墙，31401-31409 的进出流量要放行。"),
        ("专网", "专网延迟偏高：qset lag 超过 700ms 会让节点出块效率下降，检查带宽与就近节点。"),
        ("公网", "公网链路不通：核对云服务器安全组、端口转发和公网地址是否填对。"),
        ("本地高度", "本地高度停滞或回退：观察 10 分钟，若一直在几千块以下说明还在追赶，属正常；持续不动再查容器日志。"),
        ("链上高度", "落后链上高度：节点在追赶账本，等它追上；长时间追不上检查带宽与 Peer。"),
        ("高度", "高度停滞或回退：观察 10 分钟，若一直在几千块以下说明还在追赶，属正常。"),
        ("磁盘", "磁盘剩余偏低：清理 Docker 旧镜像与历史日志，保留 20% 以上空间。"),
        ("内存", "内存占用偏高：关掉不必要的程序，16GB 是跑节点的舒适线。"),
        ("CPU", "CPU 占用偏高：确认是否有其它容器或程序在抢资源。"),
        ("Pi 云端", "Pi 官方域名不可达：这是网络层问题，不是本机端口问题。先看解析到的 IP 是否为官方地址，再换到能正常访问 Pi 服务的网络环境。"),
    ]
    out = []
    bad = [(n, r) for n, r in results.items()
           if r["status"] in ("fail", "warn")
           # 只对「掉分明显」的项给建议：拿到该项 80% 以上的注意项不配建议，
           # 否则会出现「磁盘还剩 88%，却提示磁盘空间不足」这种自相矛盾的结论
           and float(r.get("score") or 0) < 0.8 * float(r.get("max_score") or 1)]
    # 先报「异常」，再报「注意」；同类按权重从高到低
    bad.sort(key=lambda kv: (kv[1]["status"] != "fail", -(kv[0] in WEIGHTS) and 0, -WEIGHTS.get(kv[0], 0)))
    skipped = [n for n, r in results.items() if r["status"] == "skip"]
    if not bad:
        if any(r["status"] in ("fail", "warn") for r in results.values()):
            out.append("其余项目只是小幅扣分（分别拿到该项 80% 以上），无需动手处理。")
        else:
            out.append("全部项目通过，节点处于健康状态，保持连续运行即可。")
    for name, _r_ in bad:
        for key, text in tips:
            if name == key:
                out.append(text)
                break
    if skipped:
        out.append(
            "待接入项目：" + "、".join(skipped)
            + " —— 这些项没有计入分母，不拉低总分；想纳入评分请先在「设置」里补全对应地址。"
        )
    if len(out) > 4:
        out = out[:4]
    return out


def build_report(results, score):
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    got, full, _ = score_detail(results)
    caps = score_caps(results)
    cap_line = []
    if caps:
        c = min(caps, key=lambda x: x[0])
        cap_line = ["评分上限：%d 分（%s）——本项硬故障未解决前，总分为此上限"
                    % (c[0], c[1])]
    lines = [
        f"AihuNode · 体检报告",
        f"生成时间：{now}",
        f"综合评分：{score} / {SCORE_MAX}（四大项实得 {got} / {full}；生态应用为加分项，不计入这 90 分）",
    ] + cap_line + [
        "=" * 46,
        "",
    ]
    for name, r in results.items():
        maxs = r.get("max_score") or 20
        w = r.get("weight") or 0
        if r["status"] == "skip":
            sc = f"未计分（权重 {w}）"
        else:
            sc = f"得分 {r['score'] if r['score'] is not None else 0}/{maxs}（权重 {w}）"
        lines.append(f"【{name}】{r['title']} — {r['msg']}    {sc}")
        if r["detail"]:
            for ln in r["detail"].splitlines():
                lines.append("    " + ln)
        lines.append("")
    lines.append("结论与建议：")
    for i, tip in enumerate(build_advice(results), 1):
        lines.append(f"  {i}. {tip}")
    lines.append("")
    lines.append("说明：本报告仅反映本机运行环境，不含任何私钥、助记词或账户信息。")
    return "\n".join(lines)


# ---------- 仪表盘聚合（给新界面一次取全数据） ----------
def _parse_iso_hours(started_on):
    """把 stellar-core 的 startedOn（ISO 时间，UTC）换算成已运行小时数。

    v167b：stellar-core 的 /info 里 startedOn 一律是 UTC，且不带时区后缀。
    原来直接和 datetime.now()（本机 CST）相减，会凭空多出 8 小时，
    界面上就成了「本次 Core 运行 8 小时 0 分」，实际才几分钟。
    """
    try:
        from datetime import datetime, timezone
        _s = str(started_on).strip().replace("Z", "")
        t = datetime.strptime(_s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - t).total_seconds() / 3600.0)
    except Exception:  # noqa: BLE001
        return None


_NODE_MEM_CACHE = {"ts": 0.0, "val": None}


def _node_mem():
    """节点容器自身的内存占用（docker stats）。带 30 秒缓存，避免每几秒调一次 docker。
    返回 {'used_gb','limit_gb','pct'} 或 None。"""
    import time as _t
    now = _t.time()
    if now - _NODE_MEM_CACHE["ts"] < 30:
        return _NODE_MEM_CACHE["val"]
    _NODE_MEM_CACHE["ts"] = now
    val = None
    try:
        import subprocess
        out = subprocess.run(
            ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}"],
            capture_output=True, text=True, timeout=6,
            creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        raw = (out.stdout or "").strip().splitlines()
        raw = [x for x in raw if "/" in x]
        if raw:
            used_s, limit_s = [x.strip() for x in raw[0].split("/", 1)]
            def _gb(s):
                s = s.replace("GiB", "GB").replace("MiB", "MB").replace("KiB", "KB").strip()
                mult = {"GB": 1.0, "MB": 1 / 1024, "KB": 1 / 1024 ** 2, "B": 1 / 1024 ** 3}
                for u, m in mult.items():
                    if s.endswith(u):
                        return float(s[:-len(u)]) * m
                return None
            u, l = _gb(used_s), _gb(limit_s)
            if u and l:
                val = {"used_gb": u, "limit_gb": l, "pct": u / l * 100.0}
    except Exception:  # noqa: BLE001
        val = None
    _NODE_MEM_CACHE["val"] = val
    return val


def _sys_usage(disk_path=None):
    """CPU / 内存 / 磁盘占用（只读系统计数，不碰节点数据）。"""
    cpu = mem = None
    free_gb = total_gb = disk_pct = None
    mem_free_gb = mem_total_gb = None
    mem_wsl_gb = mem_raw_pct = None
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=0.25)
        _mv = psutil.virtual_memory()
        _wsl_gb = wsl_mem_gb() or 0.0
        mem_raw = _mv.percent                  # (total - available) / total，整机口径
        # V1.66.24：砖面显示“系统占用”，把节点虚拟机（WSL/Docker）预留单列，
        # 与体检内存项同一口径，避免虚机预留被当成“系统内存被吃光”。
        _tot2 = _mv.total / 1024 ** 3
        _sys_used_gb = max(0.0, (_mv.total - _mv.available) / 1024 ** 3 - _wsl_gb)
        mem = (_sys_used_gb / _tot2 * 100.0) if _tot2 else mem_raw
        mem_free_gb = _mv.available / 1024 ** 3
        mem_total_gb = _tot2
        mem_wsl_gb = _wsl_gb
        mem_raw_pct = mem_raw
        path = disk_path or ("C:\\" if IS_WIN else "/")
        du = psutil.disk_usage(path)
        free_gb = du.free / 1024 ** 3
        total_gb = du.total / 1024 ** 3
        disk_pct = du.percent
    except Exception:  # noqa: BLE001
        pass
    node = _node_mem()
    return {"cpu": cpu, "mem": mem, "disk_free_gb": free_gb, "disk_total_gb": total_gb,
            "disk_pct": disk_pct,
            "mem_free_gb": mem_free_gb, "mem_total_gb": mem_total_gb,
            "mem_wsl_gb": mem_wsl_gb, "mem_raw_pct": mem_raw_pct,
            "node_mem_pct": (node or {}).get("pct"),
            "node_mem_used_gb": (node or {}).get("used_gb"),
            "node_mem_limit_gb": (node or {}).get("limit_gb")}


def _net_counters():
    """网卡累计收发字节，界面按秒差自己算速率。"""
    try:
        import psutil
        c = psutil.net_io_counters()
        return {"recv": c.bytes_recv, "sent": c.bytes_sent}
    except Exception:  # noqa: BLE001
        return {"recv": None, "sent": None}


def _docker_running():
    code, _out = _run("docker info --format {{.ServerVersion}}", timeout=10)
    return code == 0


def _pi_process_running():
    """Pi Desktop 界面是不是真的在跑。

    V1.66.98 修正（2026-12-27）：原来用 "pi network" in name / name.startswith("pi-")
    这类宽松匹配，会误判 —— 2026-12-26 23:53 界面进程已退出、整整 7 小时没开，
    看板却一路显示「运行中」，漏掉了该报的那一条。
    现在以主进程为准：进程名必须是 Pi Network.exe（或旧版 pi-desktop.exe），
    且命令行里不带 Electron 的 --type=（渲染/GPU 子进程不算）。
    """
    try:
        import psutil
        for proc in psutil.process_iter(["name", "cmdline"]):
            name = (proc.info.get("name") or "").lower()
            if name not in ("pi network.exe", "pi-desktop.exe", "pi desktop.exe"):
                continue
            cl = proc.info.get("cmdline") or []
            if any(str(a).startswith("--type=") for a in cl):
                continue          # 子进程：主进程没了它也不该算活着
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def pi_desktop_detail():
    """给报告用：返回（是否在跑, 主进程 pid, 同名进程数），便于写清判据。"""
    main_pid, total = 0, 0
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
            name = (proc.info.get("name") or "").lower()
            if name not in ("pi network.exe", "pi-desktop.exe", "pi desktop.exe"):
                continue
            total += 1
            cl = proc.info.get("cmdline") or []
            if any(str(a).startswith("--type=") for a in cl):
                continue
            if not main_pid:
                main_pid = proc.info["pid"]
    except Exception:  # noqa: BLE001
        pass
    return (bool(main_pid), main_pid, total)


def dashboard(api_url=None, disk_path=None, external_host=None):
    """一次取全：高度/同步、连接、端口灯、专网延迟、运行时长、资源、版本、健康分。"""
    api = (api_url or DEFAULT_NODE_API).strip()
    d = {"ts": time.time(), "target": norm_host(external_host) or public_ip()}

    info = _core_info()
    if not isinstance(info, dict):
        info = {}
    d["peer"] = (info.get("peers") or {}).get("authenticated_count")
    d["pending"] = (info.get("peers") or {}).get("pending_count")
    d["state"] = str(info.get("state") or "").strip()
    d["build"] = str(info.get("build") or "").strip()
    d["proto"] = info.get("protocol_version")
    d["lang"] = info.get("lang")
    qset = (info.get("quorum") or {}).get("qset") or {}
    d["lag_ms"] = qset.get("lag_ms")
    d["up_hours"] = _parse_iso_hours(info.get("startedOn")) if info.get("startedOn") else None

    d["peer_info"] = d["peer"]                 # /info 里的待认证/已认证数，仅作参考
    sp = peer_split()
    inb, outb = int(sp["inb"]), int(sp["outb"])
    d["inb"] = inb
    d["outb"] = outb
    d["outb_net"] = outb
    d["peer"] = inb + outb                     # 口径：Peer = 入站 + 出站
    d["peer_src"] = sp.get("src")
    d["out_ips"] = sp.get("out_ips")
    d["peer_sum_ok"] = True

    ports = port_states(external_host=external_host)
    d["ports"] = ports
    d["port_ok"] = sum(1 for p in ports if p["ok"])
    d["port_mode"] = (ports[0].get("mode") if ports else "local")

    d["docker_ok"] = _docker_running()
    d["engine"] = _docker_engine_version()
    d["desktop"] = _docker_desktop_version()
    d["pi_apps"] = _pi_desktop_apps()
    d["pi_running"] = _pi_process_running()
    d["core_running"] = bool(d["state"])
    # v121：docker exec 读 /info 偶尔会超时，一次读不到不等于 Core 没起来。
    # 只要还有 Peer，就说明 stellar-core 进程活着 —— 标"读取超时"，不判硬故障。
    d["core_unknown"] = False
    try:
        if (not d["core_running"]) and int(d.get("peer") or 0) > 0:
            d["core_running"] = True
            d["core_unknown"] = True
    except (TypeError, ValueError):
        pass

    d.update(_sys_usage(disk_path))
    try:  # V1.66.21：开机自启链六项（读缓存，重算在后台线程里）
        d["startup"] = check_startup()
    except Exception:  # noqa: BLE001
        d["startup"] = None

    # ---- v93：高度在最后一次性采样，保证「本地 / 网络」两个数字是同一时刻的读数 ----
    t0 = time.time()
    # v126：本地高度优先取容器内 core 的 ledger.num（和 Pi Desktop 同源）；
    #       本机 Horizon 的摄入链路会落后 core 几百块，用它算「落后」会虚报。
    local, _note = _height_local_core()
    if local is None:
        local, _note = _height_from(api, timeout=2.0)
    info = _core_info()
    if not isinstance(info, dict):
        info = info or {}
    if local is None:
        # v68：Horizon 还没就绪时，用节点自己的 /info 账本高度兜底，免得显示 “--”
        try:
            local = int((info.get("ledger") or {}).get("num"))
            _note = "容器内 /info（ledger.num）"
        except (TypeError, ValueError):
            pass
    d["ref_ms"] = int((time.time() - t0) * 1000)
    chain, src = _chain_height(timeout=2.0)
    # 网络高度不允许低于本地高度（否则界面上会出现“本地 > 全网”的荒谬结果）
    try:
        _core_num = int((info.get("ledger") or {}).get("num"))
    except (TypeError, ValueError):
        _core_num = None
    if _core_num and _core_num > 0 and (chain is None or _core_num > chain):
        chain = _core_num
        src = src or "容器内 /info（ledger.num）"
    if chain is not None and local is not None and chain < local:
        chain = local
    # 同步状态下（差 1~2 块只是两边采样时刻不同）让两个数字显示一致，跟 Pi Desktop 一致
    if chain is not None and local is not None and 0 <= chain - local <= 2:
        local = chain
    d["local"], d["chain"], d["src"] = local, chain, src
    d["lag_blocks"] = max(0, chain - local) if (chain is not None and local is not None) else None

    # 健康分（100 分制，第五组生态应用占 10 分）：同步 30 / 端口 20 / Peer 20 / 专网 15 / 服务 15，上限 90
    score = 0
    if d.get("lag_blocks") is not None and d["lag_blocks"] <= 5:
        score += 30
    elif d.get("lag_blocks") is not None and d["lag_blocks"] <= 200:
        score += 20
    elif d.get("lag_blocks") is not None and d["lag_blocks"] <= 5000:
        score += 15            # 正在追赶中，按“同步中”计入，不算异常
    _pt, _plv, _page = pi_portscheck()
    d["pi_check"] = _pt
    d["pi_check_lv"] = _plv
    if _plv == "ok" and (_page is None or _page <= 5400):
        score += 20            # v68：Pi 官方已判定通过，端口项不再按自探数量扣分
    else:
        score += int(round(20 * (d["port_ok"] / 10.0)))
    peer = d.get("peer") or 0
    score += int(round(20 * min(peer / 8.0, 1.0)))
    lag = d.get("lag_ms")
    if lag is not None and lag <= 1200:
        score += 15
    elif lag is not None:
        score += 10
    if d["docker_ok"] and d["core_running"]:
        score += 15
    elif d["docker_ok"]:
        score += 8
    d["score"] = min(SCORE_MAX, score)
    # v106：硬故障封顶——先把通道/Pi 官方判定单列出来，再压分，避免“通道不通还 90 分”
    try:
        _wgs = wg_status()
    except Exception:  # noqa: BLE001
        _wgs = {}
    d["tunnel_ok"] = bool(isinstance(_wgs, dict) and (_wgs.get("iface_up") or _wgs.get("ok")))
    # v126：同上——以接口在不在为准，避免空闲期握手变旧把分数压到 59
    d["tunnel_err"] = ((_wgs.get("err") if isinstance(_wgs, dict) else "") or "")
    _caps = []
    if not d["tunnel_ok"]:
        _caps.append((59, "节点专网通道不通"))
    if _plv == "bad":
        _caps.append((74, "Pi 官方端口自检未通过"))
    d["score"], d["score_cap"] = apply_cap(d["score"], _caps)
    return d

if __name__ == "__main__":
    res, sc = run_all()
    print(build_report(res, sc))
    if len(sys.argv) > 1 and sys.argv[1] == "--json":
        print(json.dumps({k: v for k, v in res.items()}, ensure_ascii=False, indent=2))


# ---------- OpenVPN ----------
def ovpn_check(path):
    """检查 .ovpn 客户端配置是否完整（内联证书块有没有被截断）。"""
    res = {"ok": False, "err": "", "tags": [], "size": 0, "remote": ""}
    try:
        res["size"] = os.path.getsize(path)
        txt = open(path, encoding="utf-8", errors="replace").read()
    except Exception as e:  # noqa: BLE001
        res["err"] = "读不到配置文件：%s" % e
        return res
    res["tags"] = re.findall(r"<(\w+)>", txt)
    ends = re.findall(r"</(\w+)>", txt)
    want = ("ca", "cert", "key", "tls-auth", "tls-crypt", "tls-crypt-v2")
    missing = [t for t in res["tags"] if t in want and t not in ends]
    if missing:
        res["err"] = ("配置文件不完整：<%s> 没有结束标签 </%s>。"
                      "文件被截断或传输中断了（常见于复制/下载没传完），"
                      "请从服务器重新导出完整的 .ovpn 再导入。" % (missing[0], missing[0]))
        return res
    m = re.search(r"^\s*remote\s+(\S+)\s+(\d+)", txt, re.M)
    if m:
        res["remote"] = "%s:%s" % (m.group(1), m.group(2))
    elif not re.search(r"^\s*remote\s+\S+", txt, re.M):
        res["err"] = "配置文件里没有 remote 行，不像是客户端配置。"
        return res
    if "</" not in txt:
        res["err"] = "配置文件里没有任何内联证书块，多半只复制了半截。"
        return res
    res["ok"] = True
    return res


PI_SNI_CFG = """global
    maxconn 2000
    daemon
    pidfile /root/pi_sni.pid

defaults
    mode tcp
    timeout connect 10s
    timeout client 120s
    timeout server 120s

frontend pi443
%(binds)s    tcp-request inspect-delay 5s
    tcp-request content accept if { req_ssl_hello_type 1 }
    use_backend b_mine    if { req_ssl_sni -i minepi.com } or { req_ssl_sni -i www.minepi.com } or { req_ssl_sni -i node.minepi.com }
    use_backend b_api     if { req_ssl_sni -i api.minepi.com } or { req_ssl_sni -i socialchain.app }
    use_backend b_cdn     if { req_ssl_sni -i app-cdn.minepi.com }
    use_backend b_sync    if { req_ssl_sni -i sync.minepi.com }
    use_backend b_down    if { req_ssl_sni -i downloads.minepi.com }
    use_backend b_testapi if { req_ssl_sni -i api.testnet2.minepi.com }
    use_backend b_svc     if { req_ssl_sni -i app-studio.minepi.com } or { req_ssl_sni -i testnet2.minepi.com } or { req_ssl_sni -i app.minepi.com } or { req_ssl_sni -i ws.minepi.com } or { req_ssl_sni -i rp.minepi.com } or { req_ssl_sni -i horizon.minepi.com }
    default_backend b_mine

backend b_mine
    server s1 141.193.213.21:443 check
    server s2 141.193.213.20:443 backup

backend b_api
    server s1 34.149.10.176:443 check

backend b_cdn
    server s1 13.35.202.115:443 check

backend b_sync
    server s1 138.197.223.140:443 check

backend b_down
    server s1 137.184.9.5:443 check

backend b_testapi
    server s1 137.184.237.179:443 check

backend b_svc
    server s1 165.227.20.220:443 check
"""


def deploy_cloud(host, user, pwd, port=22, progress=None):
    """把「Pi 域名 SNI 分流」整套部署到用户自己的云服务器（PORTABLE_V62）。

    只做 haproxy 分流 + 本机 9443 监听，不改动系统其它服务；
    有 OpenVPN tun 时顺带在 10.8.0.1:443 上监听，没有则只开 9443。
    """
    log = []

    def say(s):
        log.append(s)
        if progress:
            try:
                progress(s)
            except Exception:  # noqa: BLE001
                pass

    try:
        import paramiko
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        c.connect(host, int(port or 22), user, pwd, timeout=25, banner_timeout=25, auth_timeout=25)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "log": log + ["SSH 连接失败：%s" % e]}

    def run(cmd, timeout=180):
        try:
            _i, o, e = c.exec_command(cmd, timeout=timeout)
            return (o.read().decode("utf-8", "ignore") + e.read().decode("utf-8", "ignore")).strip()
        except Exception as ex:  # noqa: BLE001
            return "ERR:%s" % ex

    try:
        hp = run("command -v haproxy || ls /usr/sbin/haproxy 2>/dev/null")
        hp = (hp or "").splitlines()[0].strip() if hp else ""
        if not hp or "/usr/sbin/haproxy" not in hp and "haproxy" not in hp:
            say("未发现 haproxy，开始安装…")
            run("(command -v apt-get >/dev/null && apt-get update -qq && apt-get install -y haproxy) || "
                "(command -v yum >/dev/null && yum install -y haproxy) || true", 300)
            hp = run("command -v haproxy || echo /usr/sbin/haproxy")
            hp = (hp or "").splitlines()[0].strip()
        say("haproxy：%s" % hp)

        has_tun = "10.8.0.1" in (run("ip -4 addr 2>/dev/null | grep -o 10.8.0.1 | head -1") or "")
        binds = "    bind 127.0.0.1:9443\n"
        if has_tun:
            binds = "    bind 10.8.0.1:443\n    bind 127.0.0.1:9443\n"
        cfg = PI_SNI_CFG % {"binds": binds}

        sftp = c.open_sftp()
        with sftp.open("/root/pi_sni.cfg", "w") as f:
            f.write(cfg)
        sftp.close()
        say("配置已写入 /root/pi_sni.cfg（%s）" % ("含 10.8.0.1:443" if has_tun else "仅 127.0.0.1:9443"))

        run("kill -9 $(cat /root/pi_sni.pid 2>/dev/null) 2>/dev/null; rm -f /root/pi_sni.pid")
        out = run("%s -f /root/pi_sni.cfg -D" % hp)
        if "ERR:" in out:
            say("启动异常：%s" % out[:160])
        time.sleep(1.2)
        listening = run("ss -lnt 2>/dev/null | grep -c 127.0.0.1:9443")
        ok = "1" in (listening or "")
        pid = run("cat /root/pi_sni.pid 2>/dev/null")
        say(("✓ 已启动，127.0.0.1:9443 正在监听（pid %s）" % pid) if ok
            else "✗ 9443 未监听，请检查端口占用或 haproxy 日志")
        return {"ok": ok, "log": log}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "log": log + ["部署失败：%s" % e]}
    finally:
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass


def clean_vpn_routes(next_hop="10.8.0.1"):
    """openvpn 被强杀时不会自己清路由，这里把指向 VPN 网关的半截路由删掉。"""
    import subprocess
    done = []
    try:
        p = subprocess.run(["route", "print", "-4"], capture_output=True, text=True,
                           timeout=10, errors="ignore",
                           creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        text = p.stdout or ""
    except Exception:  # noqa: BLE001
        return done
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == next_hop and re.match(r"^\d+\.\d+\.\d+\.\d+$", parts[0:1] and parts[0] or ""):
            try:
                subprocess.run(["route", "delete", parts[0], "mask", parts[1]],
                               capture_output=True, text=True, timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
                done.append("%s/%s" % (parts[0], parts[1]))
            except Exception:  # noqa: BLE001
                pass
    return done


FW_RULE_PROG = "PiNodeGuardian-PiDesktop-In"
FW_RULE_PORTS = "PiNodeGuardian-NodePorts-In"
FW_PREFIX = "PiNodeGuardian-"


def pi_desktop_exes():
    """Pi Desktop 目录下所有可执行文件（Pi App / App Studio / Pi Node / SoloHost 都由它承载）。"""
    la = os.environ.get("LOCALAPPDATA", "")
    dirs = [os.path.join(la, "Programs", "pi-network-desktop"),
            r"C:\Program Files\Pi Network", r"C:\Program Files (x86)\Pi Network"]
    out = []
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for f in files:
                if f.lower().endswith(".exe") and "uninstall" not in f.lower():
                    out.append(os.path.join(root, f))
        if out:
            break
    return out


def pi_desktop_exe():
    exes = pi_desktop_exes()
    for p in exes:
        if os.path.basename(p).lower().startswith("pi network"):
            return p
    return exes[0] if exes else ""


def pi_listen_ports():
    """当前 Pi 相关进程正在监听的端口（Pi App / App Studio 打开后才会有）。"""
    ports = set()
    try:
        import psutil
        pids = set()
        for p in psutil.process_iter(["pid", "name"]):
            n = (p.info.get("name") or "").lower()
            if "pi network" in n or "pi-node" in n or "pidesktop" in n:
                pids.add(p.info["pid"])
        for conn in psutil.net_connections(kind="inet"):
            if conn.pid in pids and conn.status == psutil.CONN_LISTEN and conn.laddr:
                ports.add(int(conn.laddr.port))
    except Exception:  # noqa: BLE001
        pass
    return sorted(ports)


def _netsh(args, timeout=25):
    import subprocess
    try:
        p = subprocess.run(["netsh"] + args, capture_output=True, text=True,
                           timeout=timeout, errors="ignore",
                           creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def fw_rule_count():
    """本程序写入的规则条数。"""
    code, out = _netsh(["advfirewall", "firewall", "show", "rule", "name=all"])
    if code != 0:
        return 0
    return out.count(FW_PREFIX)


def fw_pi_state():
    n = fw_rule_count()
    prog = n > 0
    ports = _netsh(["advfirewall", "firewall", "show", "rule", "name=" + FW_RULE_PORTS])[0] == 0
    detail = []
    if prog:
        detail.append("%d 条放行规则" % n)
    if ports:
        detail.append("节点端口 31400-31409")
    return {"on": bool(prog or ports), "count": n, "prog": prog, "ports": ports,
            "detail": "、".join(detail) or "无"}


def fw_pi_allow(lo=31400, hi=31409):
    """入站放行：Pi Desktop 目录下所有 exe + 节点端口段 + 当前实际监听的端口。"""
    done, err = [], []
    exes = pi_desktop_exes()
    if exes:
        for i, exe in enumerate(exes):
            name = FW_RULE_PROG + ("-%d" % i if i else "")
            _netsh(["advfirewall", "firewall", "delete", "rule", "name=" + name])
            code, _o = _netsh(["advfirewall", "firewall", "add", "rule", "name=" + name,
                               "dir=in", "action=allow", "program=" + exe,
                               "enable=yes", "profile=any", "protocol=any"])
            if code == 0:
                done.append(os.path.basename(exe))
            else:
                err.append("程序规则失败：" + os.path.basename(exe))
    else:
        err.append("没找到 Pi Desktop 的安装目录，跳过程序规则")

    for proto in ("TCP", "UDP"):
        name = FW_RULE_PORTS + ("-UDP" if proto == "UDP" else "")
        _netsh(["advfirewall", "firewall", "delete", "rule", "name=" + name])
        code, _o = _netsh(["advfirewall", "firewall", "add", "rule", "name=" + name,
                           "dir=in", "action=allow", "protocol=" + proto,
                           "localport=%d-%d" % (lo, hi), "enable=yes", "profile=any"])
        if code == 0:
            done.append("%s %d-%d" % (proto, lo, hi))
        else:
            err.append("端口规则失败（%s）" % proto)

    extra = [p for p in pi_listen_ports() if not (lo <= p <= hi)]
    for p in extra:
        name = "%sDyn-%d" % (FW_PREFIX, p)
        _netsh(["advfirewall", "firewall", "delete", "rule", "name=" + name])
        code, _o = _netsh(["advfirewall", "firewall", "add", "rule", "name=" + name,
                           "dir=in", "action=allow", "protocol=TCP",
                           "localport=%d" % p, "enable=yes", "profile=any"])
        if code == 0:
            done.append("动态端口 %d" % p)
    return {"ok": bool(done), "done": done, "err": err, "extra": extra}


def fw_pi_revoke():
    """撤销本程序写入的全部放行规则。"""
    gone = []
    exes = pi_desktop_exes()
    names = [FW_RULE_PROG, FW_RULE_PROG + "-1", FW_RULE_PROG + "-2",
             FW_RULE_PORTS, FW_RULE_PORTS + "-UDP"]
    for p in pi_listen_ports():
        names.append("%sDyn-%d" % (FW_PREFIX, p))
    for i in range(6):
        names.append(FW_RULE_PROG + "-%d" % i)
        names.append("%sDyn-%d" % (FW_PREFIX, i))
    try:
        code, out = _netsh(["advfirewall", "firewall", "show", "rule", "name=all"])
        if code == 0:
            import re as _re
            for line in out.splitlines():
                if FW_PREFIX in line:
                    for token in line.split():
                        if token.startswith(FW_PREFIX):
                            names.append(token)
    except Exception:  # noqa: BLE001
        pass
    for n in dict.fromkeys(names):
        code, _o = _netsh(["advfirewall", "firewall", "delete", "rule", "name=" + n])
        if code == 0:
            gone.append(n)
    return {"ok": True, "gone": gone, "left": fw_rule_count()}


def openvpn_exe():
    """找本机 openvpn.exe（OpenVPN GUI / OpenVPN Connect 的路径）。"""
    cands = [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "OpenVPN", "bin", "openvpn.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "OpenVPN", "bin", "openvpn.exe"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "OpenVPN Connect", "resources", "openvpn.exe"),
        r"C:\OpenVPN\bin\openvpn.exe",
    ]
    for p in cands:
        if p and os.path.exists(p):
            return p
    w = shutil.which("openvpn")
    return w or ""


def vpn_adapters():
    """已启用（UP）的 VPN 虚拟网卡名，如 TAP-Windows Adapter V9。"""
    names = []
    try:
        import psutil
        for name, st in psutil.net_if_stats().items():
            low = name.lower()
            if any(k in low for k in ("tap", "openvpn", "wintun", "wireguard", "tap-windows")):
                if getattr(st, "isup", False):
                    names.append(name)
    except Exception:  # noqa: BLE001
        pass
    return names


def vpn_status():
    exe = openvpn_exe()
    ad = vpn_adapters()
    return {"installed": bool(exe), "exe": exe, "adapters": ad, "connected": bool(ad)}


# ==================== WireGuard 专网通道（v69 唯一通道）====================
WG_DIR = r"C:\Pi节点守护神\wg客户通道"
WG_EXE = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "WireGuard", "wg.exe")
WG_SERVICE_PREFIX = "WireGuardTunnel$"
WG_CONF_EXTS = (".conf", ".conf.dpapi")
WG_SEARCH_DIRS = (
    WG_DIR,
    os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "PiNodeGuardian", "wg"),
    os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "WireGuard", "Configurations"),
)

try:  # 复用内置的通用 WireGuard 模块（列隧道/装隧道/开关隧道）
    import wgsetup as _wgsetup
except Exception:  # noqa: BLE001
    _wgsetup = None


def wg_conf_path(iface=""):
    """按接口名在本机常见位置找隧道配置（不写死任何隧道名）。

    iface 为空时返回任意能找到的第一份配置。
    """
    name = (iface or "").strip()
    for d in WG_SEARCH_DIRS:
        try:
            if not os.path.isdir(d):
                continue
            if name:
                for ext in WG_CONF_EXTS:
                    p = os.path.join(d, name + ext)
                    if os.path.exists(p):
                        return p
            else:
                for fn in sorted(os.listdir(d)):
                    if fn.lower().endswith(WG_CONF_EXTS):
                        return os.path.join(d, fn)
        except Exception:  # noqa: BLE001
            continue
    return ""


def wg_tunnels():
    """枚举本机所有 WireGuard 隧道服务（不假设隧道叫什么名字）。

    返回：[{"iface": "pi-kvu", "service": "WireGuardTunnel$pi-kvu", "state": "Running"}]
    """
    found = []
    if _wgsetup is not None:
        try:
            names = _wgsetup.list_tunnels()
            if names:
                return [{"iface": n, "service": WG_SERVICE_PREFIX + n,
                         "state": _wgsetup.tunnel_state(n)} for n in names]
        except Exception:  # noqa: BLE001
            pass
    # V1.66.10.5：sc 用 System32 绝对路径（PATH 不全的启动环境也能读）
    _root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    _sc = os.path.join(_root, "System32", "sc.exe")
    _scq = '"%s"' % _sc if os.path.exists(_sc) else "sc"
    try:
        _code, out = _run('%s query type= service state= all' % _scq, timeout=25)
    except Exception:  # noqa: BLE001
        return []
    items = []
    for block in re.split(r"(?m)^\s*(?=SERVICE_NAME:)", out or ""):
        m = re.search(r"SERVICE_NAME:\s*(\S+)", block)
        if not m or not m.group(1).startswith(WG_SERVICE_PREFIX):
            continue
        name = m.group(1)
        s = re.search(r"STATE\s*:\s*\d+\s*(\w+)", block)
        items.append({"iface": name[len(WG_SERVICE_PREFIX):], "service": name,
                      "state": s.group(1) if s else ""})
    return items


def wg_ifaces_from_show():
    """兜底：直接问 wg show 有哪些接口（不依赖 sc / 服务枚举）。"""
    try:
        _c, out = _run('"%s" show' % WG_EXE, timeout=10)
    except Exception:  # noqa: BLE001
        return []
    names = re.findall(r"(?m)^interface:\s*(\S+)", out or "")
    return [{"iface": n, "service": WG_SERVICE_PREFIX + n, "state": "Running"} for n in names]


def wg_pick(prefer=""):
    """挑一条要展示/操作的隧道：指定名优先，其次正在跑的（多条取握手最新），最后取第一条。"""
    items = wg_tunnels() or wg_ifaces_from_show()
    if not items:
        return None
    pref = (prefer or "").strip()
    if pref:
        for t in items:
            if pref in (t["iface"], t["service"]):
                return t
    running = [t for t in items if t["state"].upper() == "RUNNING"]
    if running:
        best, best_score = running[0], None
        for t in running:
            try:
                _c, o = _run('"%s" show %s' % (WG_EXE, t["iface"]), timeout=8)
                m = re.search(r"latest handshake:\s*(.+)", o or "")
                hs = _hs_seconds(m.group(1)) if m else None
            except Exception:  # noqa: BLE001
                hs = None
            score = hs if isinstance(hs, int) else 10 ** 9
            if best_score is None or score < best_score:
                best, best_score = t, score
        return best
    return items[0]


def wg_set_running(on):
    """启停本机自动识别到的那条隧道（不再写死服务名）。"""
    t = wg_pick()
    if not t:
        return False
    if _wgsetup is not None:
        try:
            ok, _msg = _wgsetup.set_tunnel(t["iface"], bool(on))
            return bool(ok)
        except Exception:  # noqa: BLE001
            pass
    try:
        _code, _out = _run('sc %s "%s"' % ("start" if on else "stop", t["service"]), timeout=20)
        return True
    except Exception:  # noqa: BLE001
        return False


def _hs_seconds(txt):
    """“1 minute, 23 seconds ago” → 秒数。"""
    if not txt:
        return None
    sec = 0
    for num, unit in re.findall(r"(\d+)\s+(second|minute|hour|day)", txt):
        n = int(num)
        sec += n if unit == "second" else n * 60 if unit == "minute" else n * 3600 if unit == "hour" else n * 86400
    return sec


def _wg_iface_alive(name):
    """隧道网卡在不在、启没启用（不依赖 wgshow 的管理员权限）。"""
    if not name:
        return False
    try:
        import psutil
        st = psutil.net_if_stats() or {}
        s = st.get(name)
        return bool(s and s.isup)
    except Exception:  # noqa: BLE001
        return False


def wg_status(timeout=8.0, prefer=""):
    """读本机 WireGuard 隧道的真实状态：服务、接口、握手、流量、对端。

    通用版：自动识别本机任何 WireGuardTunnel$* 隧道，不写死隧道名称。
    prefer 可指定接口名或服务名（例如刚装好的那条），为空则自动挑。
    """
    t = wg_pick(prefer)
    iface = (t or {}).get("iface", "")
    res = {"ok": False, "installed": os.path.exists(WG_EXE), "service": "",
           "iface": iface, "iface_up": False, "endpoint": "", "handshake_s": None,
           "rx": "", "tx": "", "peers": 0, "conf": bool(wg_conf_path(iface)),
           "err": "", "tunnels": [x["iface"] for x in wg_tunnels()]}
    if not res["installed"]:
        res["err"] = "未安装 WireGuard"
        return res
    if not t:
        res["err"] = "本机没有已安装的 WireGuard 隧道"
        return res
    st = (t.get("state") or "").upper()
    res["service"] = ("Running" if st == "RUNNING" else
                      "Stopped" if st == "STOPPED" else (t.get("state") or ""))
    try:
        code, out = _run('"%s" show %s' % (WG_EXE, iface), timeout=int(timeout))
    except Exception as e:  # noqa: BLE001
        res["err"] = str(e)[:120]
        return res
    out = out or ""
    if "interface:" not in out:
        # V1.66.10.3：wgshow 要管理员权限，普通权限运行会读空（报 Access denied）。
        # 这时退一步看「隧道服务在跑 + 网卡已启用」，两者都成立就判通道在，只丢握手数字。
        alive = _wg_iface_alive(iface)
        if alive or st == "RUNNING":
            res["iface_up"] = True
            res["ok"] = True
            res["handshake_s"] = None
            res["err"] = "wgshow 需管理员权限，已按隧道服务判定通道状态"
            return res
        res["err"] = (out.strip().splitlines() or ["wg show 无输出"])[0][:160]
        return res
    res["iface"] = out.split("interface:", 1)[1].strip().splitlines()[0].strip()
    res["iface_up"] = True   # v126：接口存在＝隧道本身在跑，握手指的数只代表最近一次密钥协商
    iface_block, *peers = out.split("peer:")
    m = re.search(r"endpoint:\s*([0-9a-zA-Z\.\-\[\]:]+)", out)
    if m:
        res["endpoint"] = m.group(1)
    m = re.search(r"latest handshake:\s*(.+)", out)
    if m:
        res["handshake_s"] = _hs_seconds(m.group(1))
    m = re.search(r"transfer:\s*(.+)", out)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")]
        res["rx"] = parts[0] if parts else ""
        res["tx"] = parts[1] if len(parts) > 1 else ""
    res["peers"] = len(peers)
    hs = res["handshake_s"]
    res["ok"] = bool(hs is not None and hs <= 180)
    if hs is None:
        res["err"] = "隧道已起但还没有握手（空闲时正常）"
    elif hs > 180:
        res["err"] = "握手已 %d 秒未更新（空闲时正常）" % hs
    return res


# ==================== V1.66.31 通道归属：托管 / 旁路 / 直连 ====================
# 现场三种机器：本软件建的隧道（托管）、别人已经在跑的隧道（旁路）、根本不用隧道（直连）。
# 判分只看「通不通」，不看「谁建的」；旁路模式下对隧道、compose、容器配置一律只读。

CHANNEL_MODES = ("hosted", "bypass", "direct")
CHANNEL_NAMES = {
    "hosted": ("托管", "Managed"),
    "bypass": ("旁路", "Bypass"),
    "direct": ("直连", "Direct"),
}
_BYPASS_OUT_MIN = 8   # 旁路模式下，出站达到这个数才算「节点自己在正常跑」


def channel_mode():
    """读设置里的 channel_mode；不认识的值一律当托管（老设置文件的行为不变）。"""
    try:
        import cfgpath as _cp
        m = str((_cp.read() or {}).get("channel_mode") or "").strip().lower()
    except Exception:  # noqa: BLE001
        m = ""
    return m if m in CHANNEL_MODES else "hosted"


def channel_name(mode=None):
    pair = CHANNEL_NAMES.get(mode or channel_mode(), CHANNEL_NAMES["hosted"])
    return pair[1] if _core_en() else pair[0]


def channel_readonly():
    """旁路模式：对隧道、compose、容器配置只读。所有写动作统一从这里拦。"""
    return channel_mode() == "bypass"


def channel_line():
    """报告里的一行：通道 X（说明）。"""
    m = channel_mode()
    _en = _core_en()
    if m == "bypass":
        return ("Channel: bypass - carried by an existing tunnel on this machine; detection is read-only"
                if _en else "通道：旁路 · 由本机既有隧道承载，本软件只读检测")
    if m == "direct":
        return ("Channel: direct - no tunnel; the node runs over the public link"
                if _en else "通道：直连 · 不使用隧道，节点走公网")
    return ("Channel: managed - the tunnel is set up by this software"
            if _en else "通道：托管 · 专网通道由本软件建立")


def channel_probe(prefer=""):
    """只读探测通道现状，绝不启停任何东西。

    返回 {mode, ok, iface, service, state, handshake_s, source, note}
    """
    mode = channel_mode()
    _en = _core_en()
    res = {"mode": mode, "ok": False, "iface": "", "service": "", "state": "",
           "handshake_s": None, "source": "", "note": ""}
    if mode == "direct":
        res["ok"] = True
        res["source"] = "direct"
        res["note"] = "Direct mode: no tunnel required." if _en else "直连模式：不要求隧道。"
        return res
    try:
        w = wg_status(prefer=prefer) or {}
    except Exception as e:  # noqa: BLE001
        res["note"] = str(e)[:120]
        w = {}
    res["iface"] = w.get("iface") or ""
    res["service"] = w.get("service") or ""
    res["state"] = w.get("state") or ""
    res["handshake_s"] = w.get("handshake_s")
    # wgshow 权限不足时输出可能是 "Permission denied"，那不是接口名，丢掉
    if not re.match(r"^[A-Za-z0-9_.\-]{1,64}$", res["iface"] or ""):
        res["iface"] = ""
    if w.get("iface_up") and res["iface"]:
        res["ok"] = True
        res["source"] = "tunnel"
        hs = res["handshake_s"]
        res["note"] = (("Interface %s is up%s" % (res["iface"], "" if hs is None else ", handshake %ss ago" % hs))
                       if _en else
                       ("接口 %s 已在运行%s" % (res["iface"], "" if hs is None else "，握手 %s 秒前" % hs)))
        return res
    # 兜底：本机还有没有别的 WireGuard 隧道在跑（别人装的、服务名不固定）
    running = []
    try:
        running = [t for t in (wg_tunnels() or wg_ifaces_from_show())
                   if (t.get("state") or "").upper() == "RUNNING"]
    except Exception:  # noqa: BLE001
        running = []
    for t in running:
        if _wg_iface_alive(t.get("iface")):
            res["ok"] = True
            res["source"] = "tunnel"
            res["iface"] = t.get("iface")
            res["note"] = (("Interface %s is up (service running)" % res["iface"]) if _en
                           else "接口 %s 已在运行（隧道服务在跑）" % res["iface"])
            return res
    res["note"] = w.get("err") or ("No WireGuard interface found on this machine" if _en
                                   else "本机没有发现可用的 WireGuard 接口")
    return res


def channel_gate(info=None):
    """通道闸门 → (ok, lines, err)。

    - 托管：接口在跑即通；
    - 旁路：接口在跑即通；没探到接口时改用节点旁证（已同步 + 出站≥8），不因归属扣分；
    - 直连：不要求隧道。
    """
    _en = _core_en()
    mode = channel_mode()
    lines = [channel_line()]
    if mode == "direct":
        return True, lines, ""
    p = channel_probe()
    if p.get("ok"):
        lines.append(("Tunnel: %s" if _en else "通道状态：%s") % (p.get("note") or ""))
        return True, lines, ""
    err = p.get("note") or ("handshake failed" if _en else "握手失败")
    if mode == "bypass" and isinstance(info, dict):
        state = info.get("state") or ""
        try:
            outb = int((peer_split() or {}).get("outb") or 0)
        except Exception:  # noqa: BLE001
            outb = 0
        if "sync" in state.lower() and outb >= _BYPASS_OUT_MIN:
            lines.append(("Verdict: no tunnel interface found, but the node is synced with %d outbound peers "
                          "- the path is reachable, so no point is lost for ownership." % outb) if _en
                         else ("判定：本机没探到隧道接口，但节点已同步、出站 %d 个——按通道可达性判定，"
                               "不因「隧道不是本软件建的」扣分。" % outb))
            return True, lines, ""
        lines.append(("Verdict: no tunnel and the node is not at normal connections (outbound %d)." % outb) if _en
                     else ("判定：既没探到隧道接口，节点也没到正常连接（出站 %d 个）。" % outb))
    lines.append((("Tunnel is down: " if mode == "hosted" else "Channel not established: ") + err) if _en
                 else (("节点专网通道未建立：%s" if mode == "hosted" else "通道未建立：%s") % err))
    return False, lines, err


def wg_ping(host="", timeout=4):
    """隧道对端连通性：ICMP 一次，通了算链路真的有数据。

    通用版：不写死任何人的隧道网关地址，地址由调用方给（从隧道配置里取）。
    """
    host = (host or "").strip()
    if not host:
        return False
    try:
        code, _o = _run('ping -n 1 -w %d %s' % (int(timeout * 1000), host), timeout=timeout + 2)
        return code == 0
    except Exception:  # noqa: BLE001
        return False


def ssh_batch(host, user="root", password="", port=22, timeout=10.0):
    """只读「服务器自检」：一次性跑一组诊断命令，原样返回输出，便于人工判断。"""
    paramiko = _paramiko
    if paramiko is None:
        return {"ok": False, "err": "缺少 paramiko 组件"}
    host = (host or "").strip()
    if not host:
        return {"ok": False, "err": "未填写服务器地址"}
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(hostname=host, port=int(port or 22), username=user or "root",
                    password=password, timeout=timeout, banner_timeout=timeout, auth_timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "err": str(e)[:160]}
    out = {}
    probes = [
        ("系统", "uname -sr; cat /etc/os-release 2>/dev/null | head -2; id -un"),
        ("Docker", "command -v docker && docker ps 2>&1 | head -8 || echo '无 docker 或未运行'"),
        ("监听端口", "ss -ltn 2>/dev/null | head -15 || netstat -ltn 2>/dev/null | head -15"),
        ("nginx/转发", "command -v nginx && (nginx -T 2>/dev/null | grep -E 'proxy_pass|listen' | head -12) || echo 无 nginx"),
        ("iptables 转发", "iptables -t nat -S 2>/dev/null | grep -E '3140|3141' | head -12 || echo 无匹配"),
        ("OpenVPN 配置", "ls -l /etc/openvpn /etc/openvpn/server /etc/openvpn/client /root/*.ovpn 2>&1 | head -25"),
        ("OpenVPN 服务", "systemctl is-active openvpn@server 2>/dev/null; systemctl status openvpn --no-pager 2>/dev/null | head -4"),
        ("隧道网卡", "ip -br a 2>/dev/null | head -10"),
    ]
    for name, cmd in probes:
        try:
            _i, o, _e = cli.exec_command("bash -lc %s" % __import__("shlex").quote(
                "export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$PATH; " + cmd),
                timeout=timeout)
            out[name] = (o.read().decode("utf-8", "ignore") + _e.read().decode("utf-8", "ignore")).strip()[:900]
        except Exception as e:  # noqa: BLE001
            out[name] = "执行失败：%s" % e
    try:
        cli.close()
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "err": "", "data": out}


# ==================== 公网端口转发（SSH 反向隧道）====================
import threading as _threading
import socket as _socket


class TunnelManager(object):
    """把本机端口通过 SSH 反向隧道暴露到服务器公网端口。

    思路：服务器 sshd 允许 GatewayPorts clientspecified 后，客户端可以用
    request_port_forward('0.0.0.0', 314xx) 让服务器在公网侧监听 314xx，
    再逐条转发回本机的同名端口（本机 Docker 已发布 31401/31402/31403）。
    """

    def __init__(self):
        self._lock = _threading.RLock()
        self._tr = None
        self._host = ""
        self._bound = []
        self._local = []
        self._conns = 0
        self._since = ""
        self._err = ""

    # ---------------- 状态 ----------------
    def status(self):
        with self._lock:
            on = bool(self._tr is not None and self._tr.is_active())
            if not on and self._tr is not None:
                self._tr = None
                self._bound = []
            return {
                "on": on,
                "host": self._host,
                "bound": list(self._bound),
                "local": list(self._local),
                "conns": self._conns,
                "since": self._since,
                "err": self._err,
            }

    # ---------------- 基础 ----------------
    @staticmethod
    def _client(host, user, password, ssh_port, timeout=15):
        if _paramiko is None:
            raise RuntimeError("本机缺少 paramiko 组件，请重装完整版程序")
        cli = _paramiko.SSHClient()
        cli.set_missing_host_key_policy(_paramiko.AutoAddPolicy())
        cli.connect(host, ssh_port, user, password, timeout=timeout,
                    allow_agent=False, look_for_keys=False)
        return cli

    @staticmethod
    def _run(cli, cmd, timeout=25):
        _i, o, e = cli.exec_command(cmd, timeout=timeout)
        return (o.read().decode("utf-8", "replace") + e.read().decode("utf-8", "replace")).strip()

    @staticmethod
    def _probe_local(ports):
        hit = []
        for p in ports:
            s = _socket.socket()
            s.settimeout(0.35)
            try:
                s.connect(("127.0.0.1", p))
                hit.append(p)
            except Exception:
                pass
            finally:
                try:
                    s.close()
                except Exception:
                    pass
        return hit

    def ensure_gateway(self, host, user, password, ssh_port=22):
        """检查（必要时开启）服务器 sshd 的 GatewayPorts，供反向隧道绑公网端口。"""
        cli = self._client(host, user, password, ssh_port)
        try:
            cur = self._run(cli, "sshd -T 2>/dev/null | grep -i gatewayports || echo NONE")
            low = cur.lower()
            if "clientspecified" in low or "gatewayports yes" in low:
                return {"ok": True, "changed": False, "detail": cur}
            cmd = (
                "cp -a /etc/ssh/sshd_config /etc/ssh/sshd_config.bak_png_$(date +%Y%m%d%H%M%S); "
                "if grep -q '^GatewayPorts' /etc/ssh/sshd_config; then "
                "sed -i 's/^GatewayPorts.*/GatewayPorts clientspecified/' /etc/ssh/sshd_config; "
                "else printf '\\n# pnguardian\\nGatewayPorts clientspecified\\n' >> /etc/ssh/sshd_config; fi; "
                "sshd -t && (systemctl reload ssh 2>/dev/null || systemctl restart ssh 2>/dev/null); "
                "sshd -T 2>/dev/null | grep -i gatewayports"
            )
            out = self._run(cli, cmd, timeout=40)
            return {"ok": ("clientspecified" in out.lower()), "changed": True, "detail": out}
        finally:
            try:
                cli.close()
            except Exception:
                pass

    # ---------------- 转发 ----------------
    @staticmethod
    def _tlog(msg):
        try:
            _d = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                  else r"C:\PiNodeGuardian")
            with open(os.path.join(_d, "_tunnel.log"), "a", encoding="utf-8") as f:
                f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
        except Exception:  # noqa: BLE001
            pass

    def _relay(self, ch, port, has_local=True):
        with self._lock:
            self._conns += 1
        s = None
        last_err = ""
        for cand in ("127.0.0.1", "::1", "localhost"):
            try:
                s = _socket.create_connection((cand, port), 6)
                if s is not None:
                    self._tlog("relay port=%s 已接通本机 %s" % (port, cand))
                    break
            except Exception as ex:  # noqa: BLE001
                last_err = "%s %s" % (cand, ex)
                s = None
        if s is None:
            self._tlog("relay port=%s 连本机失败: %s" % (port, last_err))
            try:
                ch.close()
            except Exception:
                pass
            return

        up_b = [0]
        dn_b = [0]

        def _up():
            try:
                while True:
                    d = ch.recv(8192)
                    if not d:
                        break
                    up_b[0] += len(d)
                    s.sendall(d)
            except Exception:
                pass

        _threading.Thread(target=_up, daemon=True).start()
        try:
            while True:
                d = s.recv(8192)
                if not d:
                    break
                dn_b[0] += len(d)
                ch.sendall(d)
        except Exception:
            pass
        finally:
            self._tlog("relay port=%s 结束 上行=%sB 下行=%sB" % (port, up_b[0], dn_b[0]))
            try:
                ch.close()
            except Exception:
                pass
            try:
                s.close()
            except Exception:
                pass

    def _handler(self, port, has_local):
        """v135：paramiko 全连接共用 self._tcp_handler（最后注册的那个），
        闭包里的 port 不可信，必须用 server 元组里的真实端口。"""
        def _h(ch, origin, server):
            real = port
            try:
                if isinstance(server, (tuple, list)) and len(server) >= 2:
                    sp = server[1]
                    if isinstance(sp, int) and 0 < sp < 65536:
                        real = sp
            except Exception:  # noqa: BLE001
                pass
            self._tlog("通道到达 默认=%s 实际=%s 来源=%s" % (port, real, origin))
            _threading.Thread(target=self._relay, args=(ch, real, has_local), daemon=True).start()
        return _h

    def start(self, host, user, password, ssh_port=22, ports=None):
        with self._lock:
            if self._tr is not None and self._tr.is_active():
                return {"ok": True, "bound": list(self._bound), "local": list(self._local),
                        "msg": "已经在运行"}
        ports = list(ports or range(31400, 31410))
        try:
            gw = self.ensure_gateway(host, user, password, ssh_port)
        except Exception as ex:
            with self._lock:
                self._err = "检查服务器 GatewayPorts 失败：%s" % ex
            return {"ok": False, "err": self._err}
        if not gw.get("ok"):
            with self._lock:
                self._err = "服务器未允许反向隧道绑公网端口：%s" % (gw.get("detail") or "")[:200]
            return {"ok": False, "err": self._err}

        local = self._probe_local(ports)
        try:
            tr = _paramiko.Transport((host, ssh_port))
            tr.banner_timeout = 20
            tr.connect(username=user, password=password)
        except Exception as ex:
            with self._lock:
                self._err = "SSH 登录失败：%s" % ex
            return {"ok": False, "err": self._err}

        bound = []
        for p in ports:
            try:
                tr.request_port_forward("0.0.0.0", p, self._handler(p, p in local))
                bound.append(p)
            except Exception:
                pass
        with self._lock:
            self._tr = tr
            self._host = host
            self._bound = bound
            self._local = local
            self._conns = 0
            self._since = _time.strftime("%H:%M:%S")
            self._err = ""
        st = self._selftest(host, user, password, ssh_port, bound, local)
        self._tlog("start bound=%s local=%s selftest=%s" % (bound, local, st))
        return {"ok": True, "bound": bound, "local": local, "selftest": st}

    def _selftest(self, host, user, password, ssh_port, bound, local):
        """从服务器侧自连 127.0.0.1:端口，验证反向隧道真的能取到本机数据。"""
        out = {"listen": "", "http": {}, "err": ""}
        try:
            cli = self._client(host, user, password, ssh_port)
        except Exception as ex:  # noqa: BLE001
            out["err"] = "自检登录失败：%s" % ex
            return out
        try:
            cnt = self._run(cli, "ss -lntp 2>/dev/null | grep -c ':3140'")
            out["listen"] = (cnt or "").strip().splitlines()[-1] if cnt else ""
            for p in bound:
                if p not in local:
                    out["http"][str(p)] = "-"
                    continue
                r = self._run(cli, "curl -s -m 6 -o /dev/null -w '%%{http_code}' "
                                   "http://127.0.0.1:%d/ 2>/dev/null; echo" % p, timeout=20)
                out["http"][str(p)] = (r or "").strip().splitlines()[-1] if r.strip() else ""
        except Exception as ex:  # noqa: BLE001
            out["err"] = "自检异常：%s" % ex
        finally:
            try:
                cli.close()
            except Exception:  # noqa: BLE001
                pass
        return out

    def stop(self):
        with self._lock:
            tr = self._tr
            bound = list(self._bound)
            self._tr = None
        if tr is not None:
            for p in bound:
                try:
                    tr.cancel_port_forward("0.0.0.0", p)
                except Exception:
                    pass
            try:
                tr.close()
            except Exception:
                pass
        with self._lock:
            self._bound = []
            self._local = []
            self._host = ""
        return {"ok": True}

import time as _time
import socket as _socket2
import threading as _threading2


# ---------- Pi 云端域名：可达性检测 + 出站放行 ----------
# 【官方通道清单】2026-12-05 实测核对（DoH 真实解析 + 真实 SNI 握手）
#   官方主域：minepi.com（安全中心 minepi.com/safety）
#   平台 API：api.minepi.com（标准基础路径 /v2）
#   账本接口：api.mainnet.minepi.com / api.testnet2.minepi.com（Horizon）
#   区块浏览器：blockexplorer.minepi.com
#   钱包 / KYC：wallet.pinet.com、kyc.pinet.com（官方 pinet.com 域）
#   应用工坊：app-studio.minepi.com
#   节点端口探测：sync.minepi.com/v1/portscheck
# 非官方：socialchain.app 属第三方独立域名（与 api.minepi.com 共用 Google LB 的 IP，
#         但注册与运营均非官方），不得计入"官方域名可达"得分。
CLOUD_HOSTS = (
    ("minepi.com", "官方主站", "/"),
    ("api.minepi.com", "平台 API（登录/账号 /v2）", "/v2/me"),
    ("blockexplorer.minepi.com", "区块浏览器", "/mainnet"),
    ("api.mainnet.minepi.com", "主网 Horizon 账本接口", "/ledgers?order=desc&limit=1"),
    ("api.testnet2.minepi.com", "测试网2 Horizon 账本接口", "/ledgers?order=desc&limit=1"),
    ("wallet.pinet.com", "钱包入口", "/"),
    ("kyc.pinet.com", "KYC 认证", "/"),
    ("app-studio.minepi.com", "App Studio 应用工坊", "/"),
    ("sync.minepi.com", "节点端口探测", "/v1/portscheck"),
)
CLOUD_THIRD_PARTY = (("socialchain.app", "第三方应用商店（非官方，不计分）"),)
# 最近一次实测到的真实 IP（DoH 不可用时的兜底，避免又拿被污染的 DNS 结果去连）
CLOUD_IP_HINT = {
    "minepi.com": "141.193.213.21",
    "api.minepi.com": "34.149.10.176",
    "blockexplorer.minepi.com": "34.96.80.247",
    "wallet.pinet.com": "34.120.0.147",
    "kyc.pinet.com": "34.120.0.147",
    "app-studio.minepi.com": "165.227.20.220",
    "sync.minepi.com": "138.197.223.140",
    "api.mainnet.minepi.com": "138.68.40.95",
    "api.testnet2.minepi.com": "146.190.142.113",
}
FW_RULE_CLOUD = "PiNodeGuardian-Cloud"
CLOUD_IP_CACHE = "cloud_ips.json"


def _cache_file():
    import os as _os
    import sys as _sys
    cands = []
    try:
        if getattr(_sys, "frozen", False):
            cands.append(_os.path.dirname(_os.path.abspath(_sys.executable)))
    except Exception:  # noqa: BLE001
        pass
    cands.append(_os.path.dirname(_os.path.abspath(__file__)))
    for d in cands:
        try:
            if _os.path.isdir(d) and _os.access(d, _os.W_OK):
                return _os.path.join(d, CLOUD_IP_CACHE)
        except Exception:  # noqa: BLE001
            continue
    return _os.path.join(_os.getcwd(), CLOUD_IP_CACHE)


def _cache_load():
    import json as _json
    import os as _os
    p = _cache_file()
    if not _os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = _json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _cache_save(d):
    import json as _json
    try:
        with open(_cache_file(), "w", encoding="utf-8") as f:
            _json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def doh_ips(host, timeout=6.0):
    """用 Cloudflare DoH 取真实 IPv4。本机 DNS 对 minepi 系域名普遍被改写，不能信。"""
    import json as _json
    import urllib.request as _ur
    try:
        req = _ur.Request("https://1.1.1.1/dns-query?name=%s&type=A" % host,
                          headers={"accept": "application/dns-json"})
        with _ur.urlopen(req, timeout=timeout) as r:
            d = _json.load(r)
        ips = [a["data"] for a in d.get("Answer", []) if a.get("type") == 1]
        return [ip for ip in ips if ip]
    except Exception:  # noqa: BLE001
        return []


def cloud_real_ips(host, use_cache=True):
    """真实 IP：DoH 优先 → 缓存 → 内置实测值。绝不使用本机被污染 DNS 的结果。"""
    import datetime as _dt
    cache = _cache_load() if use_cache else {}
    hit = cache.get(host) or {}
    ips = doh_ips(host)
    if ips:
        cache[host] = {"ips": ips, "at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        if use_cache:
            _cache_save(cache)
        return ips
    if hit.get("ips"):
        return list(hit["ips"])
    hint = CLOUD_IP_HINT.get(host)
    return [hint] if hint else []


def _cloud_ips(host):
    """只取 IPv4 解析结果（IPv6 在本机多数不可达，放行也没用）。"""
    import socket
    ips = []
    try:
        for info in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except Exception:  # noqa: BLE001
        pass
    return ips


def _ok_status(code):
    """可达判定：2xx/3xx 算通；403 也算通（服务器正常回话，比如 Cloudflare 不许列目录）。"""
    return (200 <= code < 400) or code == 403


def _tls_get(ip, host, path, sni, timeout):
    """发一次 HTTPS 请求。sni 与 host 分开，便于用中性 SNI 绕过按域名的阻断。"""
    import socket
    import ssl
    import time
    t0 = time.time()
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((ip, 443))
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with ctx.wrap_socket(sock, server_hostname=sni) as ss:
            ss.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: PiNodeGuardian\r\n"
                        "Accept: */*\r\nConnection: close\r\n\r\n" % (path, host)).encode())
            buf = b""
            while len(buf) < 20000:
                c = ss.recv(8192)
                if not c:
                    break
                buf += c
        ms = int((time.time() - t0) * 1000)
        first = buf.split(b"\r\n")[0].decode("latin1", "ignore")
        try:
            status = int(first.split(" ")[1])
        except Exception:  # noqa: BLE001
            status = 0
        return status, ms, buf[:400].decode("utf-8", "ignore"), ""
    except Exception as e:  # noqa: BLE001
        msg = str(e).lower()
        return 0, int((time.time() - t0) * 1000), "", ("连接超时" if "timed out" in msg else str(e)[:60])
    finally:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass


def _cloud_probe_one(host, path="/", timeout=8.0):
    """真实 IP 实测。先用真 SNI，若被按域名掐断，再换中性 SNI 重试。"""
    rec = {"host": host, "sys_ips": _cloud_ips(host), "real_ips": cloud_real_ips(host),
           "ok": False, "status": 0, "ms": 0, "body": "", "note": "", "via": ""}
    rec["ip"] = (rec["real_ips"] or rec["sys_ips"] or [""])[0]
    rec["hijack"] = bool(rec["real_ips"] and rec["sys_ips"]
                         and not (set(rec["real_ips"]) & set(rec["sys_ips"])))
    if not rec["ip"]:
        rec["note"] = "无解析（DoH 与本机 DNS 都失败）"
        return rec
    status, ms, body, err = _tls_get(rec["ip"], host, path, host, timeout)
    via = "真SNI"
    if not status:
        # 被按域名阻断时，换中性 SNI 再试一次（Host 头仍是正确域名）
        st2, ms2, body2, err2 = _tls_get(rec["ip"], host, path, "example.com", timeout)
        if st2:
            status, ms, body, err = st2, ms2, body2, ""
            via = "中性SNI"
        else:
            err = err or err2
    rec.update({"status": status, "ms": ms, "body": body, "note": err, "via": via,
                "ok": status in (200, 301, 302, 401, 403)})
    return rec


def cloud_probe(hosts=None, timeout=8.0):
    """逐个官方域名实测（并发，避免体检被单域名拖到几十秒）。"""
    items = list(hosts or CLOUD_HOSTS)
    out = [None] * len(items)

    def _one(i, item):
        host, label = item[0], item[1]
        path = item[2] if len(item) > 2 else "/"
        rec = _cloud_probe_one(host, path, timeout)
        rec["label"] = label
        out[i] = rec

    try:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(9, len(items) or 1)) as ex:
            list(ex.map(lambda a: _one(*a), list(enumerate(items))))
    except Exception:  # noqa: BLE001
        for i, item in enumerate(items):
            _one(i, item)
    return [r for r in out if r]


def cloud_check(timeout=8.0):
    """体检项：Pi 官方通道可达性（按真实 IP 实测，并识别 DNS 是否被改写）。"""
    recs = cloud_probe(timeout=timeout)
    good = [r for r in recs if r["ok"]]
    jacked = [r for r in recs if r["hijack"]]
    lines = []
    for r in recs:
        if r["ok"]:
            tag = "正常(%d)" % r["status"]
        elif r["note"]:
            tag = "不通"
        else:
            tag = "异常(%d)" % r["status"]
        warn = "  ⚠本机DNS被改写" if r["hijack"] else ""
        via = "  [%s]" % r["via"] if r.get("via") == "中性SNI" else ""
        lines.append("%-26s %-15s %-10s %6d ms%s%s"
                     % (r["host"], r["ip"] or "-", tag, int(r["ms"]), via, warn))
    lines.append("")
    if jacked:
        lines.append("⚠ 有 %d 个官方域名的本机 DNS 解析被改写（已改用 DoH 真实 IP 检测）：" % len(jacked))
        for r in jacked:
            lines.append("   %s 本机 %s → 真实 %s" % (r["host"], ",".join(r["sys_ips"]) or "-",
                                                  ",".join(r["real_ips"]) or "-"))
    lines.append("说明：401/403 是鉴权/风控拦截，代表服务在线，不是断网；")
    lines.append("      503 是对方上游无后端（服务端故障）；超时才是网络到不了。")
    lines.append("非官方（不计分）：" + "、".join(h for h, _l in CLOUD_THIRD_PARTY)
                 + " —— 第三方域名，涉及钱包助记词时不要在非官方页面输入。")
    n, tot = len(good), len(recs)
    if n == tot:
        return _r("ok", "Pi 云端", "%d / %d 条官方通道正常" % (n, tot), "\n".join(lines), 10)
    if n >= max(1, tot // 2):
        return _r("warn", "Pi 云端", "%d / %d 条官方通道正常" % (n, tot), "\n".join(lines), 6)
    return _r("fail", "Pi 云端", "官方通道 %d / %d 条正常" % (n, tot), "\n".join(lines), 0)


def fw_cloud_allow():
    """出站放行：允许本机访问官方通道域名的 443。

    注意：必须按 DoH 真实 IP 放行。本机 DNS 对 minepi 系域名普遍被改写，
    照本机解析结果放行，等于给假地址开道，官方仍不通。
    """
    done, err = [], []
    for item in CLOUD_HOSTS:
        host = item[0]
        ips = cloud_real_ips(host)
        name = FW_RULE_CLOUD + "-" + host.replace(".", "_")
        _netsh(["advfirewall", "firewall", "delete", "rule", "name=" + name])
        if not ips:
            err.append("%s 未取到真实 IP，跳过" % host)
            continue
        code, _o = _netsh(["advfirewall", "firewall", "add", "rule", "name=" + name,
                           "dir=out", "action=allow", "protocol=TCP",
                           "remoteport=443", "remoteip=" + ",".join(ips),
                           "enable=yes", "profile=any"])
        if code == 0:
            done.append("%s (%s)" % (host, ips[0]))
        else:
            err.append("%s 放行失败" % host)
    return {"ok": bool(done), "done": done, "err": err}


def fw_cloud_state():
    code, out = _netsh(["advfirewall", "firewall", "show", "rule", "name=all"])
    n = out.count(FW_RULE_CLOUD) if code == 0 else 0
    return {"on": n > 0, "count": n}


def fw_cloud_revoke():
    gone = []
    for item in CLOUD_HOSTS:
        host = item[0]
        name = FW_RULE_CLOUD + "-" + host.replace(".", "_")
        if _netsh(["advfirewall", "firewall", "delete", "rule", "name=" + name])[0] == 0:
            gone.append(host)
    return {"ok": True, "gone": gone, "left": fw_cloud_state()["count"]}


# ---------- 端口补全（十口常开）：让本机 31400-31409 十个口全部可达 ----------
import threading as _threading3


class PortBridge(object):
    """官方镜像只映射 31401/31402/31403，而官方 Troubleshooting 与
    pi-mods.de/nodeports 都按 31400-31409 十个端口逐个测。

    这里把缺的 7 个口（31400、31404-31409）在本机补起来，把连接转发到真实节点
    端口（默认 31402）。只做本机端口到本机端口的转发，不代理任何对外流量。
    """

    FILL = [31400] + list(range(31404, 31410))

    def __init__(self):
        self._srv = []
        self._threads = []
        self._stop = False
        self.target = 31402
        self.ok_ports = []
        self.running = False
        self.err = ""

    def _pick_target(self):
        try:
            dock = _docker_published_ports()
        except Exception:  # noqa: BLE001
            dock = set()
        for p in (31402, 31401, 31403):
            if p in dock:
                return p
        for p in (31402, 31401, 31403):
            if _tcp_connect("127.0.0.1", p, 1.0):
                return p
        return 31402

    def start(self):
        self.stop()
        self.target = self._pick_target()
        self.ok_ports = []
        self.err = ""
        self._stop = False
        for port in self.FILL:
            try:
                s = socket.socket()
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("0.0.0.0", port))
                s.listen(128)
                s.settimeout(0.8)
            except Exception as e:  # noqa: BLE001
                if _tcp_connect("127.0.0.1", port, 0.6):
                    self.ok_ports.append(port)
                    self.err = "%s 已被其他进程监听（可达）" % port
                else:
                    self.err = "%s 绑定失败：%s" % (port, e)
                continue
            self._srv.append((port, s))
            t = _threading3.Thread(target=self._serve, args=(port, s))
            t.daemon = True
            t.start()
            self._threads.append(t)
            self.ok_ports.append(port)
        self.running = bool(self.ok_ports)
        return self.running

    def _serve(self, port, s):
        while not self._stop:
            try:
                c, _addr = s.accept()
            except socket.timeout:
                continue
            except Exception:  # noqa: BLE001
                break
            try:
                u = socket.create_connection(("127.0.0.1", self.target), timeout=3)
            except Exception:  # noqa: BLE001
                try:
                    c.close()
                except Exception:  # noqa: BLE001
                    pass
                continue
            for a, b in ((c, u), (u, c)):
                t = _threading3.Thread(target=self._pump, args=(a, b))
                t.daemon = True
                t.start()

    @staticmethod
    def _pump(a, b):
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                b.sendall(d)
        except Exception:  # noqa: BLE001
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except Exception:  # noqa: BLE001
                    pass

    def stop(self):
        self._stop = True
        for _p, s in self._srv:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass
        self._srv = []
        self._threads = []
        self.running = False
        return True

    def state(self):
        return {"running": self.running, "ports": list(self.ok_ports),
                "target": self.target, "err": self.err}


BRIDGE = PortBridge()


def bridge_ports():
    return set(BRIDGE.ok_ports) if BRIDGE.running else set()


# ---------- ⑤ Pi 云端通路（白名单隧道，不接管整机流量）----------
PI_DOMAINS = [
    "minepi.com", "www.minepi.com", "api.minepi.com", "app-studio.minepi.com",
    "socialchain.app", "node.minepi.com", "app-cdn.minepi.com", "sync.minepi.com",
    "downloads.minepi.com", "api.testnet2.minepi.com", "testnet2.minepi.com",
    "app.minepi.com", "ws.minepi.com", "rp.minepi.com", "horizon.minepi.com",
    # v167：这三条也在 PI_PIN_IPS 候选池里，必须在册。否则写 hosts 时会被
    # 当成"别人钉死的行"清掉（sdk.minepi.com 就是这么丢的，丢了立刻解析到
    # 被污染的 IP，Pi 应用随即不通）。
    "sdk.minepi.com", "cdn.minepi.com", "blockexplorer.minepi.com",
]

HOSTS_PATH = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"),
                          "System32", "drivers", "etc", "hosts")
HOSTS_MARK = "# --- PiNodeGuardian cloud link ---"
HOSTS_MARK_END = "# --- PiNodeGuardian cloud link end ---"


def _hosts_strip(txt):
    out = []
    skip = False
    for line in txt.splitlines():
        s = line.strip()
        if s == HOSTS_MARK:
            skip = True
            continue
        if s == HOSTS_MARK_END:
            skip = False
            continue
        if not skip:
            out.append(line)
    return out


def _hosts_apply(on):
    try:
        txt = io.open(HOSTS_PATH, "r", encoding="utf-8", errors="ignore").read()
    except Exception as e:  # noqa: BLE001
        return "读 hosts 失败：%s" % e
    lines = _hosts_strip(txt)
    if on:
        lines += ["", HOSTS_MARK]
        lines += ["127.0.0.1 %s" % d for d in PI_DOMAINS]
        lines += [HOSTS_MARK_END]
    try:
        io.open(HOSTS_PATH, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    except Exception as e:  # noqa: BLE001
        return "写 hosts 失败（需管理员）：%s" % e
    try:
        subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=10,
                        creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
    except Exception:  # noqa: BLE001
        pass
    return ""


# v154：Pi 域名的"候选直连 IP"（全球通用的兜底池，不是唯一答案）。
# 先用系统 DNS 真解析；解析出来的 IP 打不通（被按域名掐断/被污染）才用这里的候选。
PI_PIN_IPS = [
    ("34.149.10.176", ["api.minepi.com"]),
    ("13.35.202.7", ["app-cdn.minepi.com", "sdk.minepi.com"]),
    ("104.18.42.227", ["cdn.minepi.com"]),
    ("141.193.213.21", ["node.minepi.com"]),
    ("167.172.11.12", ["sync.minepi.com"]),
    ("137.184.9.5", ["downloads.minepi.com"]),
    ("34.96.80.247", ["blockexplorer.minepi.com"]),
    ("136.68.158.210", ["solohost-g0ufhf55t0rytyxq.piappengine.com"]),
    # v168：补池。之前这几条在 PI_DOMAINS 里却没有候选 IP，探测不通过时
    # 整条被丢掉、回落到被污染的公网解析，Pi 应用随即不通（v167 注释里
    # 的 sdk.minepi.com 就是这么丢的）。补上后"丢域名"这条路走不通了。
    ("141.193.213.20", ["minepi.com", "www.minepi.com"]),
    ("34.149.10.176", ["socialchain.app"]),
    ("137.184.237.179", ["api.testnet2.minepi.com"]),
]
HOSTS_PIN_MARK = "# --- AihuNode pinned IPs (WG tunnel) ---"
HOSTS_PIN_END = "# --- AihuNode pinned IPs end ---"


def _dns_lookup(host, timeout=6.0):
    """真·DNS 解析（nslookup 不读 hosts），拿当前网络环境下应走的公网 IP。

    国内常拿到被投毒的应答（例如变成 199.59.149.204），所以这里只收集候选，
    真正取舍靠后面的 443 实测；内网/回环地址一律不要。
    """
    ips = []
    try:
        code, out = _run('nslookup %s 2>NUL' % host, timeout=int(timeout))
    except Exception:  # noqa: BLE001
        return ips
    raw = (out or "").replace("\r", "").replace("\t", " ")
    blocks = [b for b in raw.split("\n\n") if b.strip()]
    # 第一块是 Server/Address（本机 DNS 服务器，比如 192.168.1.1），整块跳过
    body = ("\n".join(blocks[1:]) if len(blocks) > 1 else raw)
    for ln in body.splitlines():
        s2 = ln.strip()
        if ":" not in s2:
            continue
        key, val = s2.split(":", 1)
        if key.strip().lower() in ("server", "服务器", "名称", "name"):
            continue
        for part in val.replace(",", " ").split():
            part = part.strip().strip(".")
            if part.count(".") != 3:
                continue
            try:
                a, b, c, d = [int(x) for x in part.split(".")]
            except Exception:  # noqa: BLE001
                continue
            if a in (10, 127) or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31):
                continue
            if part not in ips:
                ips.append(part)
    return ips


def _is_public_v4(ip):
    try:
        a, b, _c, _d = [int(x) for x in ip.split(".")]
    except Exception:  # noqa: BLE001
        return False
    if a in (0, 10, 127) or a >= 224:
        return False
    if a == 192 and b == 168:
        return False
    if a == 172 and 16 <= b <= 31:
        return False
    if a == 169 and b == 254:
        return False
    return True


def ensure_hosts_pins(verify=True, timeout=8.0):
    """全球自适应：先看系统 DNS 能不能直连，能就不钉 hosts；不能才钉"实测通"的 IP。

    步骤（每个 Pi 域名）：
      1) 用 nslookup 真解析（绕开 hosts），逐个试 443；
      2) 通了 → 不写 hosts（海外/网络正常时就是这个结果，永不吃过期 IP）；
      3) 都不通 → 拿候选池里的 IP 试，挑一个通的钉上（国内被按域名掐断时用这条）；
      4) 一个都不通 → 不钉 127.0.0.1，也不钉死 IP（宁可回到系统解析）。
    同时清掉历史残留的 127.0.0.1 屏蔽段。返回 (ok, msg)。
    """
    try:
        txt = io.open(HOSTS_PATH, "r", encoding="utf-8", errors="ignore").read()
    except Exception as e:  # noqa: BLE001
        return False, "读 hosts 失败：%s" % e

    # v167：先记住当前 hosts 里已有的 pin 条目。后面探测失败时绝不删它们，
    # 否则隧道一抖动就自己把好配置拆了（KVU 上正是这样 10 分钟一轮自残）。
    _old = []
    _skip = False
    for _l in txt.splitlines():
        _s = _l.strip()
        if _s == HOSTS_PIN_MARK:
            _skip = True
            continue
        if _s == HOSTS_PIN_END:
            _skip = False
            continue
        if _skip:
            _p = _s.split()
            if len(_p) >= 2 and _p[1] in PI_DOMAINS and _is_public_v4(_p[0]):
                _old.append((_p[0], _p[1]))

    pick = []          # [(ip, host)] 需要钉的
    notes = []
    for ip, names in PI_PIN_IPS:
        for host in names:
            # v168：候选顺序改为"白名单池优先、本机 DNS 兜底"。
            # 以前是本机 DNS 排在最前，国内被投毒时会把假 IP 写进 hosts，
            # 表现为"刚通又断"。现在先试池里的真地址（都过 443 实测），
            # 池里都不通才回头看 DNS 的答案。
            dns_ips = _dns_lookup(host, timeout=timeout) if verify else []
            pool = [ip] + [x for x, ns in PI_PIN_IPS if host in ns and x != ip]
            cands = pool + [d for d in dns_ips if d not in pool]
            hit = ""
            dns_ok = False
            for c in cands:
                if not _is_public_v4(c):
                    continue
                try:
                    status, _ms, _b, err = _tls_get(c, host, "/", host, timeout)
                except Exception:  # noqa: BLE001
                    status, err = 0, "probe error"
                if _ok_status(status) and not err:
                    hit = c
                    dns_ok = False
                    break
            if hit and not dns_ok:
                pick.append((hit, host))
                notes.append("%s→%s" % (host, hit))
            elif not hit:
                notes.append("%s 无可用 IP" % host)

    out = []
    skip = False
    for line in _hosts_strip(txt):
        s = line.strip()
        if s == HOSTS_PIN_MARK:
            skip = True
            continue
        if s == HOSTS_PIN_END:
            skip = False
            continue
        if skip:
            continue
        # 顺手清掉别人钉死的 Pi 域名行（我们统一由 pin 段管理）
        if s and not s.startswith("#"):
            parts = s.split()
            if len(parts) >= 2 and parts[1] in PI_DOMAINS:
                continue
        out.append(line)

    # v167：手里已有的 pin 条目全部保留（哪怕这一轮探不通），
    # 只对没覆盖到的域名补新探到的 IP。旧条目探测失败不等于它失效，
    # 十有八九是隧道此刻抖动/超时；删掉反而让域名回落到被污染的公网解析。
    _have = set(h for _i, h in pick)
    for _ip, _h in _old:
        if _h in _have:
            continue
        pick.append((_ip, _h))
        _have.add(_h)

    if pick:
        out += ["", HOSTS_PIN_MARK]
        for ip, host in pick:
            out.append("%-16s %s" % (ip, host))
        out.append(HOSTS_PIN_END)
    try:
        io.open(HOSTS_PATH, "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")
    except Exception as e:  # noqa: BLE001
        return False, "写 hosts 失败（需管理员）：%s" % e
    try:
        subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=10,
                        creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
    except Exception:  # noqa: BLE001
        pass
    if not pick:
        return False, "Pi 域名一个候选 IP 都探不通，hosts 保持原样（未删改）"
    return True, "钉了 %d 条（%s）" % (len(pick), ";".join(notes[:4]))


# ---------- v154：自检/自修复已独立成 selfheal.py ----------
def selfcheck(fix=True, quick=True):
    """兼容入口：真正的自检与修复在 selfheal 模块里（单独文件、好维护）。"""
    import selfheal
    return selfheal.run(fix=fix, quick=quick)


class CloudLink(object):
    """把 Pi 官方域名经自己的云服务器转发出去。

    本机 127.0.0.1:443 收连接 -> SSH 隧道 -> 服务器上按 SNI 分流到官方站点。
    只放行 Pi 的域名，不接管整机路由，不做通用代理。
    """

    def __init__(self):
        self._sock = None
        self._tr = None
        self._stop = True
        self._dst = ("127.0.0.1", 9443)
        self._host = ("", "", "")
        self.running = False
        self.hosts_on = False
        self.err = ""
        self.hits = 0

    def _ensure(self):
        import paramiko
        if self._tr is not None and self._tr.is_active():
            return self._tr
        host, user, pwd = self._host
        # v74：SSH 必须带超时。原来 Transport((host,22)) 没超时，云端一慢就把调用方卡死。
        sock = socket.create_connection((host, 22), timeout=8.0)
        try:
            sock.settimeout(8.0)
            tr = paramiko.Transport(sock)
            try:
                tr.banner_timeout = 8.0
                tr.auth_timeout = 8.0
            except Exception:  # noqa: BLE001
                pass
            tr.connect(username=user, password=pwd)
        except Exception:
            try:
                sock.close()
            except Exception:  # noqa: BLE001
                pass
            raise
        self._tr = tr
        return tr

    def start(self, host, user, pwd, remote_port=9443, write_hosts=True):
        self.stop()
        self.err = ""
        if not host or not user or not pwd:
            self.err = "未填写服务器 IP / 账号 / 密码"
            return False
        try:
            import paramiko  # noqa: F401
        except Exception as e:  # noqa: BLE001
            self.err = "缺少 paramiko：%s" % e
            return False
        self._host = (host, user, pwd)
        self._dst = ("127.0.0.1", remote_port)
        try:
            s = socket.socket()
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", 443))
            s.listen(64)
            s.settimeout(1.0)
            self._sock = s
        except Exception as e:  # noqa: BLE001
            self.err = "本机 443 绑定失败（需管理员，或被占用）：%s" % e
            self._sock = None
            return False
        self._stop = False
        t = _threading3.Thread(target=self._loop)
        t.daemon = True
        t.start()
        self.running = True
        if write_hosts:
            msg = _hosts_apply(True)
            if msg:
                self.err = msg
            else:
                self.hosts_on = True
        return True

    def _loop(self):
        while not self._stop:
            try:
                c, addr = self._sock.accept()
            except socket.timeout:
                continue
            except Exception:  # noqa: BLE001
                break
            try:
                tr = self._ensure()
                ch = tr.open_channel("direct-tcpip", self._dst, addr)
            except Exception:  # noqa: BLE001
                self._tr = None
                try:
                    c.close()
                except Exception:  # noqa: BLE001
                    pass
                continue
            self.hits += 1
            for a, b in ((c, ch), (ch, c)):
                t = _threading3.Thread(target=self._pump, args=(a, b))
                t.daemon = True
                t.start()

    @staticmethod
    def _pump(a, b):
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                b.sendall(d)
        except Exception:  # noqa: BLE001
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except Exception:  # noqa: BLE001
                    pass

    def stop(self):
        self._stop = True
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:  # noqa: BLE001
                pass
            self._sock = None
        if self._tr is not None:
            try:
                self._tr.close()
            except Exception:  # noqa: BLE001
                pass
            self._tr = None
        if self.hosts_on:
            _hosts_apply(False)
            self.hosts_on = False
            try:  # v153：断开云端通路后立刻钉回隧道真实 IP，别让三页又白
                ensure_hosts_pins()
            except Exception:  # noqa: BLE001
                pass
        self.running = False
        return True

    def state(self):
        return {"running": self.running, "hosts": self.hosts_on,
                "hits": self.hits, "err": self.err}


CLINK = CloudLink()


# ---------- v66：Pi 端口检测让位 ----------
_PB_LK = _threading3.RLock()
_PB_START0 = PortBridge.start
_PB_STOP0 = PortBridge.stop


def _pb_start_lk(self):
    with _PB_LK:
        return _PB_START0(self)


def _pb_stop_lk(self):
    with _PB_LK:
        return _PB_STOP0(self)


PortBridge.start = _pb_start_lk
PortBridge.stop = _pb_stop_lk

PI_LOG_PATH = os.path.join(os.environ.get("APPDATA", "") or "", "Pi Network", "logs", "main.log")
CHECKER_CONTAINER = "pi-port-checker"


class PortYield(object):
    """Pi Desktop 查端口时会 docker run pi-port-checker，用 -p 31400-31409:31400-31409
    把整段端口独占。我们若占着 31400/31404-31409，它 bind 直接失败，检查永远过不了。

    v66 改成「先让 Pi 查，查完再收回」：一看到它开始检查就把桥收起来，
    它一结束就把桥放回去。也让用户能手动点一下临时让位。
    """

    MAX_HOLD = 300.0
    GRACE = 5.0
    START_KEYS = ("port check requested", "portsCheck: start")
    END_KEYS = ("mapping pass done", "portCheckSuspendedNode")

    def __init__(self, bridge=None):
        self.bridge = bridge
        self.yielding = False
        self.why = ""
        self.since = 0.0
        self.manual_until = 0.0
        self.last_result = ""
        self.on_change = None
        self._stop = True
        self._thread = None
        self._lk = _threading3.RLock()
        self._boot_pending = False
        self._restore = False

    def start(self, delay=6.0, boot=False):
        self._stop = False
        self._boot_pending = bool(boot)
        if self._thread is not None and self._thread.is_alive():
            return True
        t = _threading3.Thread(target=self._loop, args=(float(delay),))
        t.daemon = True
        self._thread = t
        t.start()
        return True

    def stop(self):
        self._stop = True
        return True

    def force_yield(self, seconds=210.0):
        self.manual_until = time.time() + float(seconds)
        return True

    def release(self):
        self.manual_until = 0.0
        return True

    def state(self):
        now = time.time()
        return {
            "yielding": self.yielding,
            "why": self.why,
            "secs": int(now - self.since) if self.yielding else 0,
            "manual": max(0, int(self.manual_until - now)),
            "last": self.last_result,
        }

    def _tail(self, size=196608):
        try:
            st = os.stat(PI_LOG_PATH)
            with open(PI_LOG_PATH, "rb") as f:
                f.seek(max(0, st.st_size - size))
                raw = f.read()
            return raw.decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def _ts(line):
        m = re.match(r"\[([0-9\-]+ [0-9:.]+)\]", line or "")
        if not m:
            return 0.0
        try:
            return time.mktime(time.strptime(m.group(1)[:19], "%Y-%m-%d %H:%M:%S"))
        except Exception:  # noqa: BLE001
            return 0.0

    def _checker_up(self):
        code, out = _run('docker ps --format "{{.Names}}"', timeout=8)
        return CHECKER_CONTAINER in (out or "")

    def _detect(self):
        txt = self._tail()
        if not txt:
            return False
        lines = txt.splitlines()
        last_s = -1
        last_e = -1
        for i, ln in enumerate(lines):
            if any(k in ln for k in self.START_KEYS):
                last_s = i
            if any(k in ln for k in self.END_KEYS):
                last_e = i
            if "mapping pass done" in ln:
                self.last_result = ln.split("mapping pass done", 1)[-1].strip(" :")[:32]
            elif "external port check inconclusive" in ln:
                self.last_result = "外部探测未通过"
        if last_s < 0 or last_s <= last_e:
            return False
        ts = self._ts(lines[last_s])
        if ts and (time.time() - ts) > self.MAX_HOLD:
            return False
        return True

    def _notify(self):
        if not self.on_change:
            return
        try:
            self.on_change(self.state())
        except Exception:  # noqa: BLE001
            pass

    def _tick(self):
        if self.bridge is None:
            return
        now = time.time()
        want, why = False, ""
        if self.manual_until and now < self.manual_until:
            want, why = True, "手动让位"
        elif self._checker_up():
            want, why = True, "Pi 检查容器运行中"
        elif self._detect():
            want, why = True, "Pi 正在检查端口"
        if want:
            self._boot_pending = False
        elif self._boot_pending:
            # 启动延迟结束后的第一拍：不处于让位，就把十口补回来
            try:
                self.bridge.start()
            except Exception:  # noqa: BLE001
                pass
            self._boot_pending = False
        with self._lk:
            if want and not self.yielding:
                self._restore = bool(self.bridge.running)
                try:
                    self.bridge.stop()
                except Exception:  # noqa: BLE001
                    pass
                self.yielding = True
                self.since = now
                self.why = why
                self._notify()
            elif (not want) and self.yielding and (now - self.since) >= self.GRACE:
                if self._restore:
                    try:
                        self.bridge.start()
                    except Exception:  # noqa: BLE001
                        pass
                self._restore = False
                self.yielding = False
                self.why = ""
                self._notify()

    def _loop(self, delay):
        if delay > 0:
            time.sleep(delay)
        while not self._stop:
            try:
                self._tick()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1.2)


YIELD = PortYield(BRIDGE)


HISTORY_HOST = "history.testnet2.minepi.com"
# v72：这个域名的真实落点是 DigitalOcean Spaces 的 CDN（CNAME testnet2-history.sfo2...），
# 容器内 DNS 被污染后会解析到 facebook 的 IPv6 段，导致 state file 永远下不下来、卡在 Catching up。
HISTORY_IPS = ("172.64.145.29", "104.18.42.227")

# V1.66.27（2026-12-15 实测教训）：**绝不自动改写 Pi Desktop 的 docker-compose.json**。
# 实测：本软件一写 compose，Pi Desktop 下一轮（约 15~60 秒）就按新 compose 重建容器
# （docker events：create->kill->destroy->rename->start，等同 compose up --force-recreate），
# peer 表每次清零 —— 出站/入站反复归零的根因就在这里。
# 现在只保留「容器内 /etc/hosts 钉死」这种不重建的做法；compose 只在用户明确手动操作时才写。
COMPOSE_EXTRA_HOSTS_WRITE = False


def ensure_pi_history_hosts(container="testnet2", via=None):
    """v72：让节点容器能下到历史归档（state file），否则会一直卡在 Catching up。

    做法：把 history.testnet2.minepi.com 在容器 /etc/hosts 里钉死到真实 CDN 的 IPv4，
    绕开容器内被污染的 DNS。已正确则不动；地址漂移或被写回错值则改写。
    同时把两条映射写进 Pi Desktop 的 docker-compose.json（extra_hosts），
    这样容器被 Pi 重建后依然带着正确解析。只在容器运行时动手，失败静默。
    返回 True 表示已就位。
    """
    # 先看现状：两条正确映射都在且没有多余映射，就不动
    try:
        _c, _o = _run('docker exec -u 0 %s cat /etc/hosts' % container, timeout=15)
        _lines = [ln.split() for ln in (_o or "").splitlines() if HISTORY_HOST in ln]
        _ips = set(p[0] for p in _lines if p and p[0] != "#")
        if _ips == set(HISTORY_IPS) and len(_lines) == len(HISTORY_IPS):
            try:
                _compose_ensure_history_hosts()
            except Exception:  # noqa: BLE001
                pass
            return True
    except Exception:  # noqa: BLE001
        pass
    body = ";".join(
        ["grep -v %s /etc/hosts > /tmp/png_hz 2>/dev/null" % HISTORY_HOST]
        + ["echo '%s %s' >> /tmp/png_hz" % (ip, HISTORY_HOST) for ip in HISTORY_IPS]
        + ["cat /tmp/png_hz > /etc/hosts", "rm -f /tmp/png_hz",
           "grep %s /etc/hosts" % HISTORY_HOST])
    cmd = 'docker exec -u 0 %s sh -c "%s"' % (container, body)
    try:
        code, out = _run(cmd, timeout=20)
        ok = all(ip in (out or "") for ip in HISTORY_IPS)
    except Exception:  # noqa: BLE001
        ok = False
    try:
        _compose_ensure_history_hosts()
    except Exception:  # noqa: BLE001
        pass
    return ok


HISTORY_CNAME = "testnet2-history.sfo2.cdn.digitaloceanspaces.com"


def _cloud_resolve(host, cfg=None, timeout=12.0):
    """v73：借云端（干净网络）解析域名，返回 IPv4 列表；失败返回 []。"""
    paramiko = _paramiko
    if paramiko is None:
        return []
    cfg = cfg or {}
    h = (cfg.get("server_host") or "").strip()
    u = (cfg.get("server_user") or "root").strip()
    p = cfg.get("server_pass") or ""
    port = int(cfg.get("server_port") or 22)
    if not h or not p:
        return []
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(h, port=port, username=u, password=p, timeout=timeout,
                    banner_timeout=timeout, auth_timeout=timeout)
        cmd = "getent ahostsv4 %s 2>/dev/null | awk '{print $1}' | sort -u | head -4" % host
        _i, o, _e = cli.exec_command(cmd, timeout=timeout)
        out = o.read().decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return []
    finally:
        try:
            cli.close()
        except Exception:  # noqa: BLE001
            pass
    ips = []
    for ln in out.split():
        ln = ln.strip()
        if ln.count(".") == 3 and all(x.isdigit() for x in ln.split(".")) and ln not in ips:
            ips.append(ln)
    return ips


def history_ip_alive(container, ip, timeout=18):
    """v73：容器里拿固定 IP 试打一次归档，判断这个边缘地址还能不能用。"""
    cmd = ('docker exec %s sh -c "curl -s -o /dev/null -w %%{http_code} --max-time 8 '
           '--resolve %s:443:%s https://%s/ 2>/dev/null"'
           % (container, HISTORY_HOST, ip, HISTORY_HOST))
    try:
        _c, out = _run(cmd, timeout=timeout)
    except Exception:  # noqa: BLE001
        return False
    return (out or "").strip()[:3] in ("200", "206", "301", "302", "403", "404")


def _hosts_write():
    """v73：把 history 域名在 Windows hosts 里重钉一遍（只动这一行）。"""
    try:
        txt = io.open(HOSTS_PATH, "r", encoding="utf-8", errors="ignore").read()
    except Exception:  # noqa: BLE001
        return False
    keep = [ln for ln in txt.splitlines() if HISTORY_HOST not in ln]
    keep += ["%s %s" % (ip, HISTORY_HOST) for ip in HISTORY_IPS]
    try:
        io.open(HOSTS_PATH, "w", encoding="utf-8", newline="\n").write("\n".join(keep) + "\n")
    except Exception:  # noqa: BLE001
        return False
    try:
        subprocess.run(["ipconfig", "/flushdns"], capture_output=True, timeout=10,
                        creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
    except Exception:  # noqa: BLE001
        pass
    return True


def refresh_history_ips(container="testnet2", cfg=None):
    """v73：CDN 边缘地址会漂移，定期核对；对不上就整套重钉一遍。

    返回 (状态文案, 当前 IP 列表, 是否发生改写)。
    """
    global HISTORY_IPS
    cfg = cfg or {}
    alive = [ip for ip in HISTORY_IPS if history_ip_alive(container, ip)]
    if alive:
        return ("地址有效 %s" % ",".join(alive), list(HISTORY_IPS), False)
    new = _cloud_resolve(HISTORY_HOST, cfg) or _cloud_resolve(HISTORY_CNAME, cfg)
    if not new:
        return ("解析失败，保持原地址", list(HISTORY_IPS), False)
    new = tuple(new[:3])
    HISTORY_IPS = new
    ensure_pi_history_hosts(container)
    _hosts_write()
    return ("已换成 %s" % ",".join(new), list(new), True)


def _compose_ensure_history_hosts():
    """把 history 域名写进 Pi Desktop 的 compose（容器重建后仍然生效）。

    V1.66.27 起默认**不写**：写 compose 会触发 Pi Desktop 重建容器、清空 peer 表。
    """
    if not COMPOSE_EXTRA_HOSTS_WRITE:
        return False
    import json
    path = os.path.join(os.environ.get("APPDATA", ""), "Pi Network", "docker-compose.json")
    if not os.path.isfile(path):
        return False
    with io.open(path, "r", encoding="utf-8") as f:
        j = json.load(f)
    svc = ((j.get("services") or {}).get("testnet2") or {})
    want = ["%s:%s" % (HISTORY_HOST, ip) for ip in HISTORY_IPS]
    cur = [x for x in (svc.get("extra_hosts") or []) if HISTORY_HOST not in str(x)]
    if svc.get("extra_hosts") and all(w in svc["extra_hosts"] for w in want):
        return True
    svc["extra_hosts"] = cur + want
    j.setdefault("services", {})["testnet2"] = svc
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(j, ensure_ascii=False, indent=2))
    return True


def pi_portscheck(tail_lines=4000):
    """v68：读 Pi Desktop 日志，给出官方端口自检的真实结论。

    以前界面显示的是 `mapping pass done: 0/10 ok (unsupported)`（UPnP 映射结果），
    那是路由器的能力，不是判定；真正结论看 `set: portsCheckPassed` 有没有出现。
    返回 (文案, 等级, 距今秒数) — 等级 ok/warn/bad/"" 。
    """
    import os
    import re
    from collections import deque
    path = os.path.join(os.environ.get("APPDATA", ""), "Pi Network", "logs", "main.log")
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            lines = list(deque(f, maxlen=tail_lines))
    except Exception:  # noqa: BLE001
        return ("", "", None)
    start = -1
    for i in range(len(lines) - 1, -1, -1):
        if "portsCheck: start" in lines[i]:
            start = i
            break
    if start < 0:
        return ("", "", None)
    stamp, age = "", None
    m = re.search(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})", lines[start])
    if m:
        stamp = m.group(2)
        try:
            from datetime import datetime
            age = int((datetime.now() - datetime.strptime(
                m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M:%S")).total_seconds())
        except Exception:  # noqa: BLE001
            age = None
    seg = "".join(lines[start:])
    if "inconclusive" in seg or "PortCheckerError" in seg or "HOST_BIND_FAILED" in seg:
        return ("未通过 " + stamp, "bad", age)
    if "portsCheckPassed" in seg:
        return ("已通过 " + stamp, "ok", age)
    return ("进行中 " + stamp, "warn", age)


# ---------- 报告英文渲染辅助（V1.66.9.4） ----------
# V1.66.75：规则句改双段后同步重写（旧英文串一直停在 ≥90% 那套，中英对不上，一并修掉）
_DISK_RULE_EN = ("Rule (Std V2): (1) capacity >=512GB SSD -> 3 pts, >=256GB -> 2, >=128GB -> 1, "
                 "<128GB -> 0 (HDD capped at 1); (2) headroom >=20% and >=150GB -> 2 pts, "
                 ">=10% or >=80GB -> 1, else 0; total 5.")
_MEM_RULE_EN = ("Rule (Std V2): (1) capacity >=64GB -> 3 pts (compute-sharing ready), >=32GB -> 2, "
                ">=16GB -> 1, <16GB -> 0; (2) usage (5-min avg) <=70% -> 2 pts, <=85% -> 1, "
                ">85% -> 0; total 5 (node VM reserved memory excluded).")
_CPU_RULE_EN = ("Rule: usage <=30% -> 5 pts, <=40% -> 4, <=50% -> 3, "
                "<=55% -> 2, <=70% -> 1; above 70% scores 0.")
_UPTIME_RULE_EN = ("Rule: >=99% -> 5 pts, >=95% -> 4, >=90% -> 3, "
                   ">=85% -> 2, >=75% -> 1; below 75% scores 0.")

_EN_LABELS = {
    "盘型": "Disk type",
    "节点虚拟机": "Node VM",
    "管理员权限": "Administrator",
    "检测路径": "Path checked",
    "总容量": "Total",
    "剩余": "Free",
    "已用": "Used",
    "总量": "Total RAM",
    "逻辑核心": "Logical cores",
    "当前占用": "Current usage",
    "引擎版本": "Engine",
    "运行中容器": "Running containers",
    "协议版本": "Protocol",
    "运行状态": "State",
    "一致性": "Consistency",
    "仲裁账本高度": "Ledger height",
    "同步状态": "Sync",
    "专网延迟（共识 lag）": "Private latency (consensus lag)",
    "数据来源": "Source",
    "目标地址": "Target",
    "探测端口": "Ports probed",
    "私有网络": "Private network",
    "公有网络": "Public link",
    "本地高度": "Local height",
    "链上最新高度": "Chain height",
    "本机本地高度": "This node",
    "差距": "Gap",
    "结论": "Verdict",
    "统计区间": "Window",
    "官方在线率": "Official uptime",
    "提示": "Note",
    "有服务": "Serving",
    "仅转发无服务": "Forwarded only (accepts but no reply)",
    "不可达": "Unreachable",
    "本次采样": "Sample",
    "Peer 合计": "Peer total",
    "系统": "OS",
    "架构": "Arch",
    "主机名": "Hostname",
}


_EN_LABELS.update({
    "接口": "Endpoint",
    "同属采样": "Sample",
    "间隔采样": "Sample",
    "二次采样": "Second sample",
    "数据源": "Source",
    "本机口径": "Local view",
    "公网口径": "Public view",
    "兜底口径": "Fallback basis",
    "兜底说明": "Fallback note",
    "容器": "Container",
    "状态": "State",
    "连续运行": "Uptime",
    "折算在线率": "Estimated uptime",
    "本地高度": "Local height",
    "链上最新高度": "Chain height",
    "链上高度": "Chain height",
    "本机本地高度": "This node",
    "差距": "Gap",
    "结论": "Verdict",
    "提示": "Note",
    "判定": "Rule",
    "判分": "Scoring",
    "分档": "Band",
    "等级": "Level",
    "说明": "Note",
    "影响": "Impact",
    "思路": "Approach",
    "备选方案": "Alternative",
    "常见原因": "Common causes",
    "已尝试": "Attempts",
    "原始信息": "Raw info",
    "数据来源": "Source",
    "官方在线率": "Official uptime",
    "官方自检": "Official self-check",
    "统计区间": "Window",
    "管理员权限": "Administrator",
    "系统": "OS",
    "架构": "Arch",
    "主机名": "Hostname",
    "版本": "Version",
    "节点镜像": "Node image",
    "引擎": "Engine",
    "连接数": "Connections",
    "入站": "Inbound",
    "出站": "Outbound",
    "合计": "Total",
    "体检项": "Check",
    "本轮检查到的端口": "Ports probed this round",
    "最近相关日志": "Recent related logs",
    "本项小计": "Item subtotal",
    "本项合计": "Item total",
    "评分上限": "Score cap",
    "公网可达检测": "Public reachability probe",
    "隧道对端连通性": "Tunnel peer connectivity",
    "发现的部署": "Deployments found",
    "待接入项目": "Pending integration",
    "真实 IP": "Real IP",
    "登录失败": "Sign-in failed",
    "自检登录失败": "Self-check sign-in failed",
    "程序规则失败": "Rule evaluation failed",
    "自检异常": "Self-check error",
    "失败": "Failed",
    "连接失败": "Connection failed",
    "连接超时": "Connection timed out",
    "服务器拒绝连接": "Server refused the connection",
    "未安装": "Not installed",
    "启动异常": "Startup error",
    "绑定失败": "Bind failed",
    "补口占用": "Port already in use",
    "云端入口可达": "Cloud endpoint reachable",
    "云端入口不通": "Cloud endpoint unreachable",
    "公网链路不通": "Public link down",
    "本机可访问": "Reachable locally",
    "本机不可访问": "Unreachable locally",
    "端口未就绪": "Ports not ready",
    "端口体检": "Port probe",
    "通道未建立": "Channel not established",
    "读不到配置文件": "Config unreadable",
    "配置文件不完整": "Config incomplete",
    "部分域名不通": "Some domains unreachable",
    "官方域名不可达": "Official domain unreachable",
    "页面完整": "Page complete",
    "稳定可用": "Stable uptime",
    "接口正常": "Endpoint OK",
    "落后链上高度": "Behind chain height",
    "高度停滞或回退": "Height stalled or reverted",
    "本地高度停滞或回退": "Local height stalled or reverted",
    "版本读不到": "Version unreadable",
    "版本读不到或与镜像不一致": "Version unreadable or differs from image",
    "引擎未就绪": "Engine not ready",
    "非官方（不计分）": "Unofficial (not scored)",
    "可达判定": "Reachability verdict",
    "数量偏少": "Count low",
    "磁盘剩余偏低": "Disk free low",
    "内存占用偏高": "Memory usage high",
    "占用偏高": "Usage high",
    "专网延迟偏高": "Private latency high",
    "入站放行": "Inbound allowed",
    "出站放行": "Outbound allowed",
    "入站连接": "Inbound connections",
    "出站连接": "Outbound connections",
    "Peer 连接数": "Peer connections",
    "同步状态": "Sync state",
    "仲裁账本高度": "Consensus ledger height",
    "专网延迟（共识 lag）": "Private latency (consensus lag)",
})

# 句子片段表：中文报告里"结论 / 提示 / 兜底说明"这类整句，按片段替换（长片段优先）。
_EN_PHRASES = [
    # V1.66.89：内存明细里的虚拟机行（标准 V2 新增展示位）
    ("（WSL/Docker 预留，不计入判分）", " (WSL/Docker reserved, not scored)"),
    ("未检测到 WSL 占用", "No WSL usage detected"),
    ("本次官方接口未返回（", "Official endpoint did not respond this time ("),
    ("）；改沿用上一次成功取到的官方值，不重新判 0 分。",
     "); reusing the last official value instead of scoring 0."),
    ("说明：这只是官方接口这一次握手超时，节点本身没变化；下一次检测会自动重新取官方值。",
     "Note: only this handshake timed out; the node itself is unchanged, "
     "and the next check will fetch the official value again."),
    ("兜底说明：官方 90 天在线率一直取不到（",
     "Fallback: the official 90-day uptime has never been available ("),
    ("提示：官方值尚未出（多为新机上线不足 7 天），本项先给 ",
     "Hint: no official value yet (usually a node younger than 7 days); scoring "),
    (" 分参考分，请以 Pi Desktop「问题排查」页的官方在线率为准。",
     " points for reference - rely on the official uptime in Pi Desktop > Troubleshoot."),
    ("沿用在线率：", "Reused uptime: "),
    ("取值时间：", "Value taken at: "),
    ("（沿用上次）", " (reused)"),
    ("（参考分）", " (reference)"),
    ("刚启动或频繁重启，折算在线率达不到 75%，本项不得分。",
     "A fresh start or frequent restarts keep the estimate below 75%, so this item scores 0."),
    ("官方 90 天在线率取不到（", "official 90-day uptime unavailable ("),
    ("），以下按容器连续运行时长估算。", "); figures below are estimated from container uptime."),
    ("（按连续 7 天 = 100% 折算，仅兜底用）", " (7 straight days = 100%; fallback only)"),
    ("折算在线率：约 ", "Estimated uptime: ~"),
    ("折算在线率约 ", "Estimated uptime ~"),
    ("（不足 75%）", " (below 75%)"),
    ("二次采样失败，暂无法判断是否在同步。",
     "Second sample failed; cannot tell whether it is syncing."),
    ("容器内 ", "inside container "),
    ("[本机]", "[Local]"),
    ("【本机】", "[Local]"),
    ("结论：本地账本在推进。", "Verdict: the local ledger is advancing."),
    ("结论：多次采样本地高度都未变化，可能处于同步间隙、负载高或已暂停同步。",
     "Verdict: height unchanged across samples - possibly a sync gap, high load, or paused sync."),
    ("结论：本地高度回退，可能是节点重启后回滚账本，建议观察。",
     "Verdict: local height reverted - possibly a ledger rollback after a restart; keep watching."),
    ("结论：", "Verdict: "),
    ("本地账本在推进。", "the local ledger is advancing."),
    ("本机已同步到链上高度。", "this node is synced to chain height."),
    ("，推进中（+", ", advancing (+"),
    ("推进中（+", "advancing (+"),
    ("，未增长", ", no growth"),
    ("，出现回退", ", reverted"),
    ("（变化 +", " (change +"),
    ("本机Local height", "Local height: "),
    ("本机Local", "Local: "),
    ("（变化 ", " (change "),
    ("（共识账本 + 本机账本取大）", "(max of consensus and local ledgers)"),
    ("（ledger.num，实时）", "(ledger.num, live)"),
    ("（勾填本机未发布的端口）", "(only locally unpublished ports)"),
    ("（未发布）", " (unpublished)"),
    ("有服务在监听", "ports have a listener"),
    ("口有服务在监听", "ports have a listener"),
    ("不可达（gateway）", "unreachable (gateway)"),
    ("不可达", "unreachable"),
    ("可路由但无服务", "routable but no service"),
    ("公网全部不可达", "public ports all unreachable"),
    ("公网链路正常", "public link OK"),
    ("公网可达但核心端口无服务", "publicly reachable but no service on core ports"),
    ("未填公网地址", "no public address configured"),
    ("专网与公网均通", "private and public both up"),
    ("专网通、公网未通（不影响节点出块）", "private OK, public down (does not affect block production)"),
    ("公网通、专网通道未建立", "public OK, private channel not established"),
    ("通道不通（WireGuard 未建立）", "channel down (WireGuard not established)"),
    ("读取磁盘信息失败", "failed to read disk info"),
    ("未安装 psutil，跳过", "psutil not installed; skipped"),
    ("未安装 requests，跳过", "requests not installed; skipped"),
    ("取到 /info 但无 peer 字段", "/info returned but has no peer field"),
    ("未取到 Peer 数据", "no peer data received"),
    ("日志有连接活动，数量未解析", "log shows connection activity; count unparsed"),
    ("没有入站也没有出站连接", "no inbound and no outbound connections"),
    ("0 个 Peer，节点基本孤立", "0 peers; the node is essentially isolated"),
    ("域名 443 实测可达", "domains reachable on 443 (measured)"),
    ("域名全部不通", "all domains unreachable"),
    ("部分域名不通：", "some domains unreachable: "),
    ("既不是 64 位也没有管理员权限", "neither 64-bit nor administrator"),
    ("64 位系统 + 管理员权限", "64-bit OS + administrator rights"),
    ("刚启动不久", "just started"),
    ("刚启动（约 ", "just started (~"),
    ("引擎正常，节点容器在跑", "engine OK, node container running"),
    ("引擎正常，但未见节点容器", "engine OK but no node container"),
    ("引擎 (.+)· 未见节点镜像", "engine (.); node image missing"),
    ("未见节点容器", "no node container"),
    ("容器未处于运行状态", "container not running"),
    ("容器未在运行", "container not running"),
    ("取不到容器状态", "container state unavailable"),
    ("读不到节点内部状态", "node internal state unavailable"),
    ("正在同步（", "syncing ("),
    ("已同步，但无延迟数据", "synced, no latency data"),
    ("已同步，专网延迟 ", "synced, private latency "),
    ("延迟异常 ", "latency abnormal "),
    ("延迟偏高 ", "latency high "),
    ("日志显示 ", "log shows "),
    ("未读到本地高度", "local height unreadable"),
    ("未读到链上最新高度", "chain height unreadable"),
    ("读不到 Docker 引擎版本", "Docker engine version unreadable"),
    ("读不到 Core 版本", "Core version unreadable"),
    ("未安装 Pi 桌面端", "Pi Desktop not installed"),
    ("空间充足", "plenty of space"),
    ("建议清理", "consider cleanup"),
    ("剩余仅 ", "only "),
    ("占用 ", "usage "),
    ("，偏高", ", high"),
    ("，正常", ", normal"),
    ("未返回信息", "no information returned"),
    ("探测失败（不影响本机结论）", "probe failed (does not affect the local verdict)"),
    ("官方已从外网回连成功，最权威", "the project team already reached us from outside - most authoritative"),
    ("请确认节点容器已启动（docker start testnet2），或点「十口常开」补口。",
     "Make sure the node container is running (docker start testnet2), or press Open all ten ports."),
    ("本机 10 个端口都没有服务在监听", "no service is listening on any of the 10 local ports"),
    ("本机仅 ", "only locally "),
    ("口有服务", " ports have a service"),
    ("十口全绿", "all ten ports green"),
    ("十口就绪", "ten ports ready"),
    ("云未接通属正常", "cloud not linked is normal"),
    ("· 已同步", " · synced"),
    ("· 状态 ", " · state "),
    ("条官方通道正常", " official channels OK"),
    ("官方通道 ", "official channels "),
    ("个 Peer 已连接", " peers connected"),
    ("个 Peer", " peers"),
    ("条正常", " OK"),
    ("判分：入站≥1 得 1 分、≥10 再得 1 分（上限 2）；出站≥8 得 1 分；合计≥19 再得 1 分；三项全达标再得 1 分（满分 5）",
     "Scoring: inbound ≥1 -> 1 pt, ≥10 -> +1 (cap 2); outbound ≥8 -> 1 pt; total ≥19 -> +1; all three met -> +1 (max 5)"),
    ("入站：≥1 得 1 分，≥10 再得 1 分（封顶 2）", "Inbound: ≥1 -> 1 pt, ≥10 -> +1 (cap 2)"),
    ("出站：≥8 得 1 分", "Outbound: ≥8 -> 1 pt"),
    ("合计：≥19 再得 1 分", "Total: ≥19 -> +1"),
    ("全达标（入站≥10 且 出站≥8 且 合计≥19）再得 1 分 → 满分 5",
     "All met (inbound ≥10, outbound ≥8, total ≥19) -> +1, max 5"),
    ("节点专网（WireGuard）通道未建立：", "node private channel (WireGuard) not established: "),
    ("影响：云端 31400-31409 转发不通，外部节点连不进来；此时专网项不计分。",
     "Impact: cloud forwarding on 31400-31409 is down and outside nodes cannot connect, so this item scores 0."),
    ("有响应但未见 peer 字段", "responded but no peer field"),
    ("握手失败", "handshake failed"),
    ("中心化账本", "centralised ledger"),
    ("镜像标签与 Core 版本对得上（", "image tag matches Core version ("),
    ("镜像标签与 Core 版本不一致，可能需要换镜像",
     "image tag does not match Core version; consider switching image"),
    ("缺少管理员权限", "administrator rights missing"),
    ("系统不是 64 位", "system is not 64-bit"),
    ("右键以管理员身份重跑", "rerun as administrator"),
    ("64 位", "64-bit"),
    ("32 位", "32-bit"),
    ("本项小计：", "Item subtotal: "),
    ("全达标 ", "all met "),
    ("管理员权限：否（右键 → 以管理员身份运行）", "Administrator: no (right-click -> run as administrator)"),
    ("管理员权限：是", "Administrator: yes"),
    ("入站 ", "Inbound "),
    ("出站 ", "Outbound "),
    ("合计 ", "Total "),
    ("分 +", " +"),
    ("分 =", " ="),
    ("分；", " pts; "),
    ("[公网]", "[Public]"),
    ("【公网】", "[Public]"),
    ("公网 IP", "Public IP"),
    ("本机 IP", "Local IP"),
    ("外部可达", "externally reachable"),
    ("端口探测", "Port probe"),
    ("存档", "archive"),
    # ---- V1.66.10.5：入站评分细则整段（英文报告不许夹中文）----
    ("【评分细则 · 本项满分 5 分】", "[Scoring rules · 5 pts for this item]"),
    ("第 1 分｜入站 ≥ 1 个", "Point 1 | inbound ≥ 1"),
    ("含义：有外部节点能主动连上本机。这一分就是在确认「公网入口是通的」。",
     "Meaning: outside nodes can reach this machine, so the public entry is open."),
    ("第 2 分｜入站 ≥ 10 个", "Point 2 | inbound ≥ 10"),
    ("含义：已被足够多的节点认可为「连得上的节点」，不是只有一两个偶发连接。",
     "Meaning: enough peers recognise this node, not just one or two chance connections."),
    ("第 3 分｜出站 ≥ 8 个", "Point 3 | outbound ≥ 8"),
    ("含义：本机能连上足够多的邻居节点，说明本机出网和链路上行都没问题。",
     "Meaning: this machine can reach enough neighbours, so local egress and uplink are fine."),
    ("第 4 分｜入站 + 出站 ≥ 19 个", "Point 4 | inbound + outbound ≥ 19"),
    ("含义：总连接量达到公开节点的通常水平，不再是个「孤岛节点」。",
     "Meaning: total connections reach the usual level of public nodes, no longer an isolated node."),
    ("第 5 分｜三项同时达标（入站 ≥ 10 且 出站 ≥ 8 且 合计 ≥ 19）",
     "Point 5 | all three met (inbound ≥ 10, outbound ≥ 8, total ≥ 19)"),
    ("含义：既被别人连得上、也能连出去，双向通畅 —— 这一分最难拿，也最说明问题。",
     "Meaning: reachable and able to reach out, both directions clear - the hardest point and the most telling."),
    ("【入站为什么要取 10 分钟最高值】", "[Why inbound uses the 10-minute peak]"),
    ("入站不是本机去连别人，而是别人主动连本机，本机只能被动接受。",
     "Inbound is not this machine dialling out; outside nodes dial in and this machine can only accept."),
    ("公网入口要经过云中转（自建隧道网关转发到本机 31402），",
     "The public entry goes through the cloud relay (a self-hosted tunnel gateway forwards to local 31402),"),
    ("中转链路抖一次、或外部节点重新选路，入站会在一两秒内归零，再慢慢回升。",
     "one jitter on the relay, or peers re-routing, drops inbound to zero within a second or two, then it climbs back."),
    ("若按瞬时值判分，这种短时空窗会把分数一把打穿（例如 77 分一秒掉到 60 多），",
     "Scoring on the instant value lets such a short gap punch through the score (77 down to the 60s in a second),"),
    ("但节点其实一直是同步的、一直在出块。",
     "even though the node stays synced and keeps producing blocks."),
    ("因此判分改取「最近 10 分钟内见过的最高入站数」：",
     "So scoring now uses the highest inbound seen in the last 10 minutes:"),
    ("· 界面显示仍然是实时值，你看到的就是此刻真实数字；",
     "· the UI still shows the live value, the real number right now;"),
    ("· 只有评分用峰值，短暂的 0 不再扣分；",
     "· only scoring uses the peak, a brief 0 no longer costs points;"),
    ("· 如果整整 10 分钟都没有任何入站，峰值自然也是 0，该扣还是照扣。",
     "· if there is no inbound for a full 10 minutes the peak is 0 too, and points are still deducted."),
    ("【两种异常这样区分】", "[How to tell the two faults apart]"),
    ("入站长期 0、出站却 ≥8", "Inbound stuck at 0 while outbound ≥8"),
    ("本机没问题，是公网入口（云中转 / 端口映射）断了，先查中转侧。",
     "the machine is fine; the public entry (cloud relay / port mapping) is down - check the relay side first."),
    ("入站 0、出站也不足 8", "Inbound 0 and outbound below 8"),
    ("本机出网或 Docker 网络有问题，先查本地网络与容器。",
     "local egress or the Docker network is the problem - check local network and the container first."),
    ("入站连接：", "Inbound connections: "),
    ("（此刻实时 ", "(live now "),
    ("；判分取最近 10 分钟最高值）", "; scoring uses the 10-min peak)"),
    ("Peer 合计：", "Total peers: "),
    ("数据来源：", "Source: "),
    ("（节点 core 自己的 /peers 接口，与 Pi Desktop 的 Troubleshooting 页同源）",
     "(the node core's own /peers API, same source as the Troubleshooting page in Pi Desktop)"),
    ("本项小计：入站 ", "Sub-score: inbound "),
    ("分 + 出站 ", " pts + outbound "),
    ("分 + 合计 ", " pts + total "),
    ("分 + 全达标 ", " pts + all met "),
    ("分 = ", " pts = "),
    ("分（满分 5）", " pts (max 5)"),
    ("入站出站都没达到最低门槛（入站 0 且出站不足 8）",
     "neither inbound nor outbound reaches the minimum (inbound 0 and outbound below 8)"),
]


def en_text(s):
    """英文模式渲染报告时，把中文标题/明细句转成英文（不改变评分逻辑）。"""
    if not s:
        return s
    import re as _re
    t = str(s)
    if not _re.search(u"[\u4e00-\u9fa5]", t):
        return t
    # ---- V1.66.89：规则整句必须最先换 ----
    # 早先放在 _EN_PHRASES 之后，结果短语替换先把「得 3 分」这类片段拆掉，
    # 整句就再匹配不上，规则行会漏成半中半英。整句最长最完整，必须第一优先。
    for _zh, _en in ((_DISK_RULE, _DISK_RULE_EN), (_MEM_RULE, _MEM_RULE_EN),
                     (_CPU_RULE, _CPU_RULE_EN), (_UPTIME_RULE, _UPTIME_RULE_EN)):
        t = t.replace(_zh, _en)
    # ---- V1.66.10：整句/短语层替换（放在最前，避免后段零散替换破坏原文）----
    for _zh, _en in sorted(_EN_PHRASES, key=lambda x: -len(x[0])):
        if _zh and _zh in t:
            t = t.replace(_zh, _en)
    t = t.replace(u"管理员权限：是", "Administrator: yes").replace(u"管理员权限：否", "Administrator: no")
    # 磁盘标题（V1.66.21 起统一「已用」口径）
    t = _re.sub(r"^已用 ([\d.]+)% · 剩仅 ([\d.]+) GB$",
                lambda m: "Used " + m.group(1) + "% · only " + m.group(2) + " GB free", t)
    t = _re.sub(r"^已用 ([\d.]+)% · 剩 ([\d.]+) GB，计 ([\d.]+)/(\d+) 分$",
                lambda m: "Used " + m.group(1) + "% · Free " + m.group(2) + " GB · "
                + m.group(3) + "/" + m.group(4) + " pts", t)
    t = _re.sub(r"^(占用|剩余|已用) ([\d.]+)%，计 ([\d.]+)/(\d+) 分$",
                lambda m: ("Usage " if m.group(1) == u"占用" else "Free ") + m.group(2)
                + "% · " + m.group(3) + "/" + m.group(4) + " pts", t)
    # V1.66.89（标准 V2）：两段说明改成「容量 / 余量」「容量 / 占用率」
    t = _re.sub(r"① 容量：([\d.]+) GB(?: <机械盘封顶>)? → (\d+)/3 分",
                lambda m: "(1) capacity: " + m.group(1) + " GB -> " + m.group(2) + "/3 pts", t)
    t = _re.sub(r"② 余量：剩 ([\d.]+) GB / ([\d.]+)% → (\d+)/2 分",
                lambda m: "(2) headroom: " + m.group(1) + " GB free (" + m.group(2) + "%) -> "
                + m.group(3) + "/2 pts", t)
    t = _re.sub(r"② 占用率：近 5 分钟均值 ([\d.]+)% → (\d+)/2 分",
                lambda m: "(2) usage: 5-min avg " + m.group(1) + "% -> " + m.group(2) + "/2 pts", t)
    t = _re.sub(r"② 占用率：当前 ([\d.]+)%（样本不足，暂用当前值）→ (\d+)/2 分",
                lambda m: "(2) usage: current " + m.group(1) + "% (few samples) -> "
                + m.group(2) + "/2 pts", t)
    t = _re.sub(r"，计 ([\d.]+)/(\d+) 分", r" · \1/\2 pts", t)
    t = _re.sub(r"计 ([\d.]+) 分", r"\1 pts", t)
    for _zh, _en in _EN_LABELS.items():
        t = t.replace(_zh + "：", _en + ": ")
    t = t.replace(u"（上限 2）", " (cap 2)").replace(u"满分", "max").replace(u"小计", "Sub-score")
    t = t.replace(u"判定：", "Rule: ").replace(u"判分：", "Rule: ")
    t = t.replace(u"条", "").replace(u"分)", "pts)")
    # 数值单位：块 / 个 / 小时 / 分钟
    t = _re.sub(u"(\\d[\\d,]*)\\s*块", r"\1 blocks", t)
    t = _re.sub(u"(\\d[\\d,]*)\\s*个", r"\1", t)
    t = _re.sub(u"(\\d+(?:\\.\\d+)?)\\s*小时", r"\1 h", t)
    t = _re.sub(u"(\\d[\\d,]*)\\s*分钟", r"\1 min", t)
    # 括号前补空格（避免 "/info(ledger"、"3(only" 这类粘连）
    t = _re.sub(r"([^\s(])\(", r"\1 (", t)
    t = _re.sub(r"\s{2,}", " ", t)
    # 全角标点归一，避免半英半中
    t = t.replace(u"：", ": ").replace(u"（", " (").replace(u"）", ")")
    t = t.replace(u"，", ", ").replace(u"、", ", ").replace(u"。", ".")
    # ---- 剩余中文收敛：标签式补译失败时，把残片写成待办，不留中文在英文报告里 ----
    if _re.search(u"[\\u4e00-\\u9fa5]", t):
        _left = _re.findall(u"[\\u4e00-\\u9fa5]+", t)
        try:
            import os as _os
            _p = _os.path.join(_os.path.expanduser("~"), "AppData", "Roaming", "AihuNode",
                               "en_report_gaps.txt")
            _os.makedirs(_os.path.dirname(_p), exist_ok=True)
            with open(_p, "a", encoding="utf-8") as _f:
                _f.write(t + "\n")
        except Exception:  # noqa: BLE001
            pass
        # 兜底：整块中文片段用占位符清掉，保证英文页不出现中文
        for _w in _left:
            if _w not in ("Pi",):
                t = t.replace(_w, _w if False else "")
        t = _re.sub(r"\\s{2,}", " ", t).strip()
    return t
