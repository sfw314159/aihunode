# -*- coding: utf-8 -*-
"""
Pi 节点体检 v1.0
只读体检：Docker / 节点容器 / 十口 31400-31409 / 区块同步 / Peer / Core 版本 / 磁盘 / 内存
不启动、不停止、不修改任何东西。
"""
import sys, os, json, time, shutil, subprocess, traceback, threading, socket, re, queue
from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import QColor, QPainter, QFont, QPen
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QFrame, QScrollArea, QSizePolicy,
)

BG = "#0B0D17"
CARD = "#141828"
DIM = "#8A93B2"
WHITE = "#F2F5FF"
MINT = "#31E1B3"
AMBER = "#F5C451"
RED = "#FF5E7A"

PORTS = list(range(31400, 31410))
DOCKER_CANDIDATES = [
    r"C:\Program Files\Docker\Docker\resources\bin\docker.exe",
    r"C:\Program Files\Docker\Docker\resources\bin\docker.EXE",
]
PI_LOG = os.path.join(os.environ.get("APPDATA", ""), "Pi Network", "logs", "main.log")
CFG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")


# ---------------- 底层 -----------------------------
def _cfg():
    try:
        with open(CFG, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _docker_exe():
    for p in DOCKER_CANDIDATES:
        if os.path.exists(p):
            return p
    return shutil.which("docker") or "docker"


def _run(args, timeout=15):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="ignore",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def _docker(*args, timeout=15):
    return _run([_docker_exe()] + list(args), timeout=timeout)


def core_info():
    """容器内 stellar-core /info：一次拿齐高度、Peer、版本。"""
    code, out = _docker("exec", "testnet2", "sh", "-c",
                        "curl -s --max-time 5 http://127.0.0.1:11626/info", timeout=20)
    if code != 0:
        return None, out.strip()[:200]
    try:
        return json.loads(out[out.find("{"):]), ""
    except Exception as e:  # noqa: BLE001
        return None, "解析 /info 失败：%s" % e


def local_listen():
    got = set()
    code, out = _run(["netstat", "-ano", "-p", "TCP"], timeout=15)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[3] == "LISTENING":
            try:
                port = int(parts[1].rsplit(":", 1)[-1])
            except Exception:  # noqa: BLE001
                continue
            if port in PORTS:
                got.add(port)
    return got


def _http_get(url, timeout=4):
    """不走系统代理的直连 GET，避免 VPN 代理挂住。"""
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"User-Agent": "PiNodeHealth/1.0"})
    return opener.open(req, timeout=timeout).read().decode("utf-8", "ignore")


def public_ip():
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip", "https://ip.3322.net"):
        try:
            ip = _http_get(url, 3).strip()
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
                return ip
        except Exception:  # noqa: BLE001
            continue
    return None


def _probe(host, ports, timeout=3.0):
    ok = []
    lock = threading.Lock()
    deadline = time.time() + timeout + 1.2

    def one(p):
        s = socket.socket()
        s.settimeout(timeout)
        try:
            s.connect((host, p))
            with lock:
                ok.append(p)
        except Exception:  # noqa: BLE001
            pass
        finally:
            s.close()

    ts = [threading.Thread(target=one, args=(p,), daemon=True) for p in ports]
    for t in ts:
        t.start()
    for t in ts:
        left = deadline - time.time()
        if left <= 0:
            break
        t.join(left)
    return sorted(ok)


def pi_portscheck():
    """(状态描述, 是否通过且新鲜, 新鲜度说明, 明细, 距上次自检秒数)"""
    try:
        txt = open(PI_LOG, "r", encoding="utf-8", errors="ignore").read()[-400000:]
    except Exception:  # noqa: BLE001
        return "没有 Pi 日志", False, "未找到 Pi Desktop 日志", "", None
    passed = "portsCheckPassed" in txt
    last_line, last_ts, n_ok_last = "", None, None
    for line in txt.splitlines():
        if "mapping pass done" in line:
            last_line = line.strip()
            try:
                n_ok_last = int(line.split("mapping pass done:")[1].strip().split("/")[0])
            except Exception:  # noqa: BLE001
                n_ok_last = None
            m = re.match(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line)
            if m:
                try:
                    last_ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
                except Exception:  # noqa: BLE001
                    pass
        elif ("port check requested" in line) or ("portsCheckPassed" in line):
            last_line = line.strip()
    age = int(time.time() - last_ts) if last_ts else None
    fresh = age is not None and age < 600
    ok = bool(n_ok_last == 10 and fresh)
    if n_ok_last is None:
        desc = "Pi 官方自检：尚无一轮完整结果" + ("（历史标记为通过）" if passed else "")
    else:
        desc = "Pi 官方自检：最后一轮 %d/10 通过%s" % (
            n_ok_last, " · %d 分钟前" % (age // 60) if age is not None else "")
    if n_ok_last == 10 and not fresh:
        desc += " · 结果可能已过期"
    note = ("自检结果新鲜（10 分钟内）" if fresh else "自检结果超过 10 分钟或没有记录，仅供参考")
    return desc, ok, note, last_line, age


def chain_height():
    """全网最新高度（Pi 官方 Testnet API）。"""
    try:
        data = json.loads(_http_get("https://api.testnet.minepi.com/ledgers?order=desc&limit=1", 6))
        recs = data.get("_embedded", {}).get("records") or []
        if recs:
            return int(recs[0].get("sequence")), ""
    except Exception as e:  # noqa: BLE001
        return None, str(e)[:100]
    return None, "无记录"


def mem_info():
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MS()
        st.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return st.dwMemoryLoad, st.ullTotalPhys / 1024 ** 3
    except Exception:  # noqa: BLE001
        return None, None


# ---------------- 体检项 -----------------------------
def check_node():
    code, out = _docker("version", "--format", "{{.Server.Version}}")
    if code != 0:
        return ("fail", "节点运行", "Docker 引擎不可用，节点跑不起来", 0, 20)
    engine = out.strip().splitlines()[-1] if out.strip() else "?"
    code2, ps = _docker("ps", "-a", "--format", "{{.Names}}|{{.Status}}")
    rows = [l for l in ps.splitlines() if l.strip()]
    node = [l for l in rows if l.split("|")[0].startswith("testnet")]
    if not node:
        return ("warn", "节点运行", "引擎正常，但没有节点容器",
                "Docker %s\n容器：%s" % (engine, "、".join(rows) or "无"), 10, 20)
    st = node[0].split("|", 1)[1].strip()
    if st.lower().startswith("up"):
        return ("ok", "节点运行", "节点容器运行中（%s）" % st, "Docker 引擎 %s · testnet2 %s" % (engine, st), 20, 20)
    return ("warn", "节点运行", "节点容器没在跑（%s）" % st, "Docker 引擎 %s 正常；把 Pi Desktop 节点开关打开即可" % engine, 8, 20)


def check_ports():
    _log("ports: local_listen")
    listen = local_listen()
    _log("ports: pi log")
    pi_txt, pi_fresh, pi_note, pi_last, pi_age = pi_portscheck()
    cfg = _cfg()
    targets = []
    _log("ports: public_ip")
    ip = public_ip()
    _log("ports: public_ip=%s" % ip)
    if ip:
        targets.append(ip)
    ext_cfg = (cfg.get("external_host") or cfg.get("公网地址") or "").strip()
    if ext_cfg and ext_cfg not in targets:
        targets.append(ext_cfg)

    ext_lines, best = [], 0
    for t in targets:
        _log("ports: probe %s" % t)
        got = _probe(t, PORTS)
        _log("ports: probe %s -> %d" % (t, len(got)))
        best = max(best, len(got))
        ext_lines.append("对外实测 %s：%d / 10 口可连%s" % (
            t, len(got), "（%s）" % "、".join(map(str, got)) if got else ""))

    lines = ["本机监听：%d / 10" % len(listen),
             "  " + "  ".join("%d%s" % (p, "开" if p in listen else "关") for p in PORTS)]
    lines += ext_lines
    lines += [pi_txt, pi_note, "自检原始记录：%s" % (pi_last or "无")]

    if best >= 10:
        if not pi_fresh or (pi_age is not None and pi_age > 300):
            lines.append("提示：Pi Desktop 里的自检快照是旧的，在节点页面点一次「Check again」会刷新成 10/10。")
        return ("ok", "十口 31400–31409", "十口全绿 · 外网 10/10 可连", "\n".join(lines), 20, 20)
    if best >= 8:
        return ("warn", "十口 31400–31409", "外网 %d/10 可连，个别口不通" % best, "\n".join(lines), 14, 20)
    if best > 0:
        return ("warn", "十口 31400–31409", "外网只通 %d/10" % best, "\n".join(lines), 8, 20)
    # 对外实测一个都不通
    if pi_fresh:
        return ("warn", "十口 31400–31409",
                "Pi 自检说通过（%d 分钟前），但我实测外网 0/10" % ((pi_age or 0) // 60),
                "\n".join(lines) + "\n提示：若刚关掉云上反向 / 改过路由，以实测为准。", 10, 20)
    if len(listen) >= 10:
        return ("warn", "十口 31400–31409", "本机十口全在监听，但外网 0/10 可连",
                "\n".join(lines) + "\n可能是 NAT 回环或公网映射缺失。", 12, 20)
    return ("fail", "十口 31400–31409",
            "十口对外不可达（本机 %d/10 监听）" % len(listen),
            "\n".join(lines) + "\n常见原因：云端反向已关闭 / 路由器未做端口映射 / 节点容器没起", 0, 20)


def pi_sync_target():
    """Pi 页面正在追赶的目标块（日志里的 'Catching up to ledger N'）。"""
    try:
        txt = open(PI_LOG, "r", encoding="utf-8", errors="ignore").read()[-200000:]
    except Exception:  # noqa: BLE001
        return None
    found = None
    for m in re.finditer(r"Catching up to ledger\s*(\d+)", txt):
        found = int(m.group(1))
    return found


def check_height():
    info, err = core_info()
    if not info:
        return ("fail", "区块同步", "读不到节点账本", "容器内 /info 不可用：%s" % err, 0, 20)
    led = (info.get("info") or {}).get("ledger") or {}
    h1, age = int(led.get("num") or 0), int(led.get("age") or 0)
    time.sleep(5)
    info2, _ = core_info()
    h2 = int((((info2 or {}).get("info") or {}).get("ledger") or {}).get("num") or h1)
    target = pi_sync_target()
    detail = "本地高度：%s\n上一账本年龄：%d 秒\n5 秒二次采样：%s（%+d）" % (
        format(h2, ","), age, format(h2, ","), h2 - h1)
    if target:
        detail += "\nPi 页面目标块：%s（还差 %s 块）" % (format(target, ","),
                                                format(max(0, target - h2), ","))
    if h2 > 0 and (h2 - h1 > 0 or age <= 120):
        return ("ok", "区块同步", "高度 %s · %s" % (format(h2, ","),
                "正在推进" if h2 > h1 else "账本新鲜"), detail, 20, 20)
    if h2 > 0 and target and target > h2:
        return ("warn", "区块同步", "追块中 · 还差 %s 块" % format(target - h2, ","), detail, 14, 20)
    if h2 > 0:
        return ("warn", "区块同步", "高度 %s 暂未推进" % format(h2, ","), detail, 12, 20)
    return ("warn", "区块同步", "账本高度为 0，可能在加载", detail, 6, 20)


def check_peer():
    info, err = core_info()
    if not info:
        return ("fail", "Peer 连接", "读不到 Peer 数据", "容器内 /info 不可用：%s" % err, 0, 20)
    p = (info.get("info") or {}).get("peers") or {}
    auth, pend = int(p.get("authenticated_count") or 0), int(p.get("pending_count") or 0)
    detail = "已认证 Peer：%d\n待握手：%d" % (auth, pend)
    if auth >= 10:
        return ("ok", "Peer 连接", "%d 个 Peer 已连接" % auth, detail, 20, 20)
    if auth > 0:
        return ("warn", "Peer 连接", "只有 %d 个 Peer 已连接" % auth, detail, 12, 20)
    return ("fail", "Peer 连接", "没有 Peer 连上", detail, 0, 20)


def check_core_version():
    info, err = core_info()
    if not info:
        code, out = _docker("ps", "-a", "--format", "{{.Names}}|{{.Image}}")
        return ("warn", "Core 版本", "版本读不到", "镜像：%s" % out.strip()[:150], 10, 20)
    inf = info.get("info") or {}
    build = str(inf.get("build") or "?")
    detail = "build：%s\n协议版本：%s\n网络：%s" % (build, inf.get("protocol_version"), inf.get("network"))
    try:
        major = int(build.lstrip("v").split(".")[0])
    except Exception:  # noqa: BLE001
        major = 0
    if major >= 28:
        return ("ok", "Core 版本", "Core %s · %s" % (build, inf.get("network")), detail, 20, 20)
    return ("warn", "Core 版本", "Core %s 偏旧" % build, detail, 12, 20)


def check_disk():
    total, used, free = shutil.disk_usage("C:\\")
    pct = free / total * 100.0
    detail = "C 盘剩余 %.1f GB（%.0f%%）" % (free / 1024 ** 3, pct)
    if pct >= 20:
        return ("ok", "磁盘空间", "磁盘空间充足", detail, 20, 20)
    if pct >= 10:
        return ("warn", "磁盘空间", "磁盘偏紧", detail, 12, 20)
    return ("fail", "磁盘空间", "磁盘快满了", detail, 0, 20)


def check_mem():
    used, total = mem_info()
    if used is None:
        return ("warn", "内存占用", "读不到内存", "", 10, 20)
    detail = "内存占用 %d%%（共 %.1f GB）" % (used, total)
    if used <= 85:
        return ("ok", "内存占用", "内存正常（%d%%）" % used, detail, 20, 20)
    if used <= 92:
        return ("warn", "内存占用", "内存偏高（%d%%）" % used, detail, 12, 20)
    return ("fail", "内存占用", "内存吃紧（%d%%）" % used, detail, 0, 20)


ITEMS = [
    ("node", "节点运行", check_node),
    ("ports", "十口 31400–31409", check_ports),
    ("height", "区块同步", check_height),
    ("peer", "Peer 连接", check_peer),
    ("core", "Core 版本", check_core_version),
    ("disk", "磁盘空间", check_disk),
    ("mem", "内存占用", check_mem),
]

COLOR = {"ok": MINT, "warn": AMBER, "fail": RED}


LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_health_check.log")


def _log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:  # noqa: BLE001
        pass


class Runner(threading.Thread):
    """后台逐项检测；每项单独计时，超过 TIMEOUT 秒就判超时，绝不拖住界面。"""
    TIMEOUT = 25

    def __init__(self, queue):
        super().__init__(daemon=True)
        self.q = queue

    def _one(self, key, label, fn, box):
        try:
            box["r"] = fn()
        except Exception:  # noqa: BLE001
            box["r"] = ("fail", label, "检测异常", traceback.format_exc()[-300:], 0, 20)

    def run(self):
        res, tot, full = {}, 0, 0
        for key, label, fn in ITEMS:
            _log("start %s" % key)
            box = {}
            t = threading.Thread(target=self._one, args=(key, label, fn, box), daemon=True)
            t.start()
            t.join(self.TIMEOUT)
            r = box.get("r")
            if r is None:
                r = ("warn", label, "该项超时（>%ds），已跳过" % self.TIMEOUT,
                     "可能是 Docker 忙或网络慢，稍后点「重新体检」再试。", 8, 20)
            _log("done %s -> %s (%.1fs)" % (key, r[0], 0))
            res[key] = r
            tot += r[4]
            full += r[5]
            self.q.put(("one", key, r))
        self.q.put(("done", int(round(tot / full * 100)) if full else 0, res))


class Ring(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(148, 148)
        self.value = 0

    def set_value(self, v):
        self.value = int(v)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box = self.rect().adjusted(6, 6, -6, -6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#161B2C"))
        p.drawRoundedRect(box, 16, 16)
        arc = box.adjusted(20, 20, -20, -20)
        p.setPen(QPen(QColor("#2A3150"), 5, Qt.DashLine))
        p.drawEllipse(arc)
        col = MINT if self.value >= 85 else (AMBER if self.value >= 60 else RED)
        p.setPen(QPen(QColor(col), 6))
        p.drawArc(arc, 90 * 16, -int(self.value * 3.6 * 16))
        p.setPen(QColor(WHITE))
        p.setFont(QFont("Microsoft YaHei", 26, QFont.Bold))
        p.drawText(box.adjusted(0, 0, 0, 10), Qt.AlignCenter, str(self.value))
        p.setFont(QFont("Microsoft YaHei", 9))
        p.setPen(QColor(DIM))
        p.drawText(box.adjusted(0, 58, 0, 0), Qt.AlignHCenter | Qt.AlignTop, "健康分")


class Row(QFrame):
    def __init__(self, key, label):
        super().__init__()
        self.setStyleSheet("background:%s;border-radius:12px;" % CARD)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 13, 16, 13)
        v.setSpacing(6)
        h = QHBoxLayout()
        h.setSpacing(10)
        self.dot = QLabel("●")
        self.dot.setStyleSheet("color:%s;font-size:14px;" % DIM)
        self.dot.setFixedWidth(14)
        self.name = QLabel(label)
        self.name.setStyleSheet("color:%s;font-size:13px;font-weight:600;" % WHITE)
        self.name.setFixedWidth(150)
        self.msg = QLabel("待检测")
        self.msg.setStyleSheet("color:%s;font-size:12px;" % DIM)
        self.msg.setWordWrap(True)
        h.addWidget(self.dot, 0)
        h.addWidget(self.name, 0)
        h.addWidget(self.msg, 1)
        v.addLayout(h)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet("color:%s;font-size:11px;padding-left:24px;" % DIM)
        self.detail.hide()
        v.addWidget(self.detail)

    def update_row(self, r):
        st, _title, msg, detail, _s, _f = r
        self.dot.setStyleSheet("color:%s;font-size:14px;" % COLOR.get(st, DIM))
        self.msg.setText(msg)
        self.msg.setStyleSheet("color:%s;font-size:12px;" % (WHITE if st != "fail" else "#FFC8D2"))
        if detail:
            self.detail.setText(detail)
            self.detail.show()


class App(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Pi 节点体检 v1.0")
        self.resize(920, 880)
        self.setStyleSheet("background:%s;" % BG)
        self.rows = {}
        self.worker = None
        self.runner = None
        self.q = queue.Queue()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 14)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(16)
        self.ring = Ring()
        head.addWidget(self.ring, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(5)
        t = QLabel("Pi 节点体检")
        t.setStyleSheet("color:%s;font-size:23px;font-weight:700;" % WHITE)
        self.state = QLabel("正在体检…")
        self.state.setStyleSheet("color:%s;font-size:13px;" % DIM)
        self.sub = QLabel("只读检测 · 不启停 Docker、不改 Pi 配置、不碰私钥")
        self.sub.setStyleSheet("color:%s;font-size:11px;" % DIM)
        self.chips = QLabel("")
        self.chips.setStyleSheet("color:%s;font-size:11px;" % DIM)
        self.chips.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(self.state)
        col.addWidget(self.sub)
        col.addSpacing(6)
        col.addWidget(self.chips)
        col.addStretch(1)
        self.btn = QPushButton("重新体检")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setFixedHeight(38)
        self.btn.setStyleSheet(
            "QPushButton{background:%s;color:#0B0D17;border:none;border-radius:19px;"
            "font-size:13px;font-weight:700;padding:0 26px;}"
            "QPushButton:hover{background:#5BF0C8;}"
            "QPushButton:disabled{background:#2A3150;color:#8A93B2;}" % MINT)
        self.btn.clicked.connect(self.start)
        col.addWidget(self.btn, 0, Qt.AlignLeft)
        head.addLayout(col, 1)
        root.addLayout(head)

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setStyleSheet("QScrollArea{background:transparent;border:none;}"
                           "QScrollBar:vertical{background:transparent;width:6px;}"
                           "QScrollBar::handle:vertical{background:#2A3150;border-radius:3px;}")
        inner = QWidget()
        inner.setStyleSheet("background:transparent;")
        self.box = QVBoxLayout(inner)
        self.box.setContentsMargins(0, 0, 4, 0)
        self.box.setSpacing(8)
        for key, label, _fn in ITEMS:
            row = Row(key, label)
            self.rows[key] = row
            self.box.addWidget(row)
        self.box.addStretch(1)
        area.setWidget(inner)
        root.addWidget(area, 1)

        self.foot = QLabel("就绪")
        self.foot.setStyleSheet("color:%s;font-size:11px;" % DIM)
        root.addWidget(self.foot)

        self.shot_path = os.environ.get("HCSHOT", "")
        QTimer.singleShot(300, self.start)

    def start(self):
        if self.runner and self.runner.is_alive():
            return
        self.btn.setEnabled(False)
        self.btn.setText("体检中…")
        self.state.setText("正在体检…")
        self.state.setStyleSheet("color:%s;font-size:13px;" % DIM)
        self.chips.setText("")
        for r in self.rows.values():
            r.msg.setText("待检测")
            r.msg.setStyleSheet("color:%s;font-size:12px;" % DIM)
            r.detail.hide()
            r.dot.setStyleSheet("color:%s;font-size:14px;" % DIM)
        self.q = queue.Queue()
        self.runner = Runner(self.q)
        self.runner.start()
        self.timer.start(150)

    def poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "one":
                    self.on_one(msg[1], msg[2])
                else:
                    self.on_done({"score": msg[1], "results": msg[2]})
                    self.timer.stop()
                    return
        except queue.Empty:
            return

    def on_one(self, key, r):
        if key in self.rows:
            self.rows[key].update_row(r)
        self.foot.setText("体检中：%s" % r[1])

    def on_done(self, payload):
        score, res = payload["score"], payload["results"]
        self.ring.set_value(score)
        if score >= 85:
            self.state.setText("节点状态良好 · %d 分" % score)
            self.state.setStyleSheet("color:%s;font-size:13px;font-weight:600;" % MINT)
        elif score >= 60:
            self.state.setText("轻微故障 · %d 分" % score)
            self.state.setStyleSheet("color:%s;font-size:13px;font-weight:600;" % AMBER)
        else:
            self.state.setText("存在阻塞问题 · %d 分" % score)
            self.state.setStyleSheet("color:%s;font-size:13px;font-weight:600;" % RED)
        n_ok = sum(1 for v in res.values() if v[0] == "ok")
        n_warn = sum(1 for v in res.values() if v[0] == "warn")
        n_fail = sum(1 for v in res.values() if v[0] == "fail")
        self.chips.setText("通过 %d 项 · 需处理 %d 项 · 阻塞 %d 项" % (n_ok, n_warn, n_fail))
        self.btn.setEnabled(True)
        self.btn.setText("重新体检")
        self.foot.setText("上次体检：%s（只读，未做任何改动）" % time.strftime("%H:%M:%S"))
        if self.shot_path:
            QTimer.singleShot(700, self._shot)

    def _shot(self):
        try:
            self.grab().save(self.shot_path)
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = App()
    w.show()
    sys.exit(app.exec())

