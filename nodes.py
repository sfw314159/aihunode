"""网络节点模块（v105）
—— 从本机 Pi Core（docker 容器内 11626 管理口）实测：可见对端节点、共识集合、账本状态。
     Pi 官方不公开全网节点总数，本模块给出的是"本节点能看到的节点数量"，可在多台机器上分别
     运行后汇总逼近全网规模。
"""

import csv
import json
import os
import subprocess
import time

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QColor
import i18n
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

C_TEXT = "#e8e2ff"
C_DIM = "#8d84a8"
C_LINE = "#3a2c63"
C_PURPLE = "#8b6bff"
C_GREEN = "#4be0a0"
C_GOLD = "#ffc247"
C_BLUE = "#5ac8fa"

CACHE_NAME = "nodes_cache.json"
NO_WIN = 0x08000000


def _base_dir():
    try:
        if getattr(__import__("sys"), "frozen", False):
            return os.path.dirname(__import__("sys").executable)
    except Exception:  # noqa: BLE001
        pass
    return os.path.dirname(os.path.abspath(__file__))


CACHE = os.path.join(_base_dir(), CACHE_NAME)


def _run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           creationflags=NO_WIN if os.name == "nt" else 0)
        return p.stdout.decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return ""


def pick_container():
    out = _run(["docker", "ps", "--format", "{{.Names}}\t{{.Image}}"])
    cands = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name, image = parts[0].strip(), parts[1].strip().lower()
        if "pi-node" in image or "pinetwork" in image or "stellar" in image or "testnet" in name:
            cands.append(name)
    for n in cands:
        if "testnet" in n or "mainnet" in n:
            return n
    return cands[0] if cands else ""


def core_get(container, path):
    if not container:
        return None
    raw = _run(["docker", "exec", container, "curl", "-s", "-m", "8",
                "http://127.0.0.1:11626" + path], timeout=20)
    raw = (raw or "").strip()
    if not raw or not raw.startswith("{"):
        return None
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return None


def _is_local_ip(ip):
    """本机/内网地址不算"链上其他节点"。"""
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
        return bool(a.is_loopback or a.is_private or a.is_link_local)
    except Exception:  # noqa: BLE001
        return True


def probe():
    """采集一次节点数据。返回 dict（ok=False 时带 err）。"""
    c = pick_container()
    if not c:
        return {"ok": False, "err": "没找到 Pi 节点容器（docker 未运行或容器名不符）", "ts": int(time.time())}
    info = core_get(c, "/info")
    if not info:
        return {"ok": False, "err": "容器 %s 的管理口 11626 无响应" % c, "ts": int(time.time())}
    info = info.get("info") or {}
    peers = core_get(c, "/peers") or {}
    quorum = core_get(c, "/quorum") or {}

    auth = peers.get("authenticated_peers") or {}
    pend = peers.get("pending_peers") or {}
    rows = []
    for direction, key in (("入站", "inbound"), ("出站", "outbound")):
        for p in (auth.get(key) or []):
            addr = str(p.get("address") or "")
            rows.append({"addr": addr, "dir": direction, "id": str(p.get("id") or ""),
                         "ver": str(p.get("ver") or ""), "lat": p.get("latency"),
                         "state": "已认证"})
    for addr in (pend.get("outbound") or []):
        rows.append({"addr": str(addr), "dir": "出站", "id": "", "ver": "", "lat": None,
                     "state": "待连接"})
    for addr in (pend.get("inbound") or []):
        rows.append({"addr": str(addr), "dir": "入站", "id": "", "ver": "", "lat": None,
                     "state": "待连接"})

    ips = set()
    local_n = 0
    for r in rows:
        ip = r["addr"].split(":")[0]
        if _is_local_ip(ip):
            local_n += 1
            r["note"] = "本机内网"
            continue
        ips.add(ip)

    st = info.get("state") or ""
    led = (info.get("ledger") or {}).get("num")
    q = quorum.get("transitive") or {}
    qs = quorum.get("qset") or {}
    started = (info.get("startedOn") or "").replace("T", " ").replace("Z", "")
    return {
        "ok": True,
        "ts": int(time.time()),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "container": c,
        "network": info.get("network") or "--",
        "state": st,
        "ledger": led,
        "protocol": info.get("protocol_version"),
        "build": info.get("build") or "",
        "started": started,
        "rows": rows,
        "auth_n": len(auth.get("inbound") or []) + len(auth.get("outbound") or []),
        "auth_in": len(auth.get("inbound") or []),
        "auth_out": len(auth.get("outbound") or []),
        "pend_n": len(pend.get("outbound") or []) + len(pend.get("inbound") or []),
        "uniq_ip": len(ips),
        "local_n": local_n,
        "q_nodes": q.get("node_count"),
        "q_agree": qs.get("agree"),
        "q_missing": qs.get("missing"),
        "q_phase": qs.get("phase") or "",
        "q_lag": qs.get("lag_ms"),
    }


def save_cache(d):
    try:
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


def load_cache():
    try:
        with open(CACHE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def fmt_n(v):
    try:
        return "{:,}".format(int(v))
    except Exception:  # noqa: BLE001
        return "--"


def fmt_up(sec):
    try:
        sec = int(sec)
    except Exception:  # noqa: BLE001
        return "--"
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return "%d 天 %d 小时" % (d, h)
    if h:
        return "%d 小时 %d 分" % (h, m)
    return "%d 分" % m


def L(zh, en):
    try:
        return en if i18n.is_en() else zh
    except Exception:  # noqa: BLE001
        return zh


_DIR_EN = {"入站": "In", "出站": "Out"}
_STATE_EN = {"已认证": "Authenticated", "待连接": "Pending"}
_NOTE_EN = {"本机内网": "local LAN"}


class ProbeThread(QThread):
    done = Signal(dict)

    def run(self):
        try:
            d = probe()
        except Exception as e:  # noqa: BLE001
            d = {"ok": False, "err": str(e), "ts": int(time.time())}
        save_cache(d)
        self.done.emit(d)


# ---------------- 详情面板 ----------------
class NodePane(QWidget):
    want_size = (1120, 760)

    COLS = [("addr", "地址（IP:端口）", 200, "Address (IP:port)"),
            ("dir", "方向", 66, "Dir"),
            ("state", "状态", 80, "State"),
            ("id", "节点 ID", 88, "Node ID"),
            ("ver", "版本", 86, "Version"),
            ("lat", "延迟 ms", 74, "Latency ms"),
            ("note", "备注", 92, "Note")]

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.data = load_cache()
        self.rows = []
        self._thread = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(9)

        self.lbl_meta = QLabel(L("正在读取节点数据…", "Reading node data…"))
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_meta)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(L(
            "查询：IP 前缀 / 节点 ID / 版本；或 入站、出站、待连接",
            "Filter: IP prefix / node ID / version, or in, out, pending"))
        self.edit.setClearButtonEnabled(True)
        self.edit.setFixedHeight(32)
        self.edit.setStyleSheet(
            "QLineEdit{background:#180f2e;border:1px solid #4a3373;border-radius:9px;"
            "color:#e8e2ff;font-size:13px;padding:0 10px;}"
            "QLineEdit:focus{border-color:#8b6bff;}")
        self.edit.textChanged.connect(self.refresh_view)
        bar.addWidget(self.edit, 3)

        for text, en, fn in ((L("重新采集", "Re-collect"), "Re-collect", self.start_probe),
                             (L("导出 CSV", "Export CSV"), "Export CSV", self.export_csv)):
            b = QPushButton(text)
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
                "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:12.5px;"
                "font-weight:700;padding:0 14px;}"
                "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
            b.clicked.connect(fn)
            bar.addWidget(b)
        lay.addLayout(bar)

        self.tiles = {}
        tiles = QHBoxLayout()
        tiles.setSpacing(9)
        for key, name in (("uniq", L("可见节点（去重 IP）", "Visible nodes (unique IP)")),
                          ("auth", L("已认证对端", "Authenticated peers")),
                          ("pend", L("待连接对端", "Pending peers")),
                          ("q", L("共识集合节点", "Consensus set")),
                          ("ledger", L("账本高度", "Ledger height"))):
            box = QFrame()
            box.setStyleSheet(
                "QFrame{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 rgba(45,30,82,0.85),"
                "stop:1 rgba(24,17,45,0.85));border:1px solid #3a2c63;border-radius:12px;}")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 7, 12, 7)
            bl.setSpacing(2)
            t = QLabel(name)
            t.setStyleSheet("font-size:11.5px;color:%s;border:0;" % C_DIM)
            v = QLabel("--")
            v.setStyleSheet("font-size:17px;font-weight:800;color:%s;border:0;" % C_TEXT)
            bl.addWidget(t)
            bl.addWidget(v)
            tiles.addWidget(box, 1)
            self.tiles[key] = v
        lay.addLayout(tiles)

        self.tb = QTableWidget(0, len(self.COLS))
        self.tb.setHorizontalHeaderLabels([L(c[1], c[3]) for c in self.COLS])
        self.tb.verticalHeader().setVisible(False)
        self.tb.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tb.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tb.setAlternatingRowColors(True)
        self.tb.setShowGrid(False)
        self.tb.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tb.setStyleSheet(
            "QTableWidget{background:#150f28;border:1px solid #3a2c63;border-radius:10px;"
            "color:#ded8f5;font-size:12.5px;alternate-background-color:#1a1233;}"
            "QHeaderView::section{background:#221741;color:#b6a9d8;border:0;padding:6px 4px;"
            "font-size:12px;font-weight:700;}"
            "QTableWidget::item:selected{background:rgba(139,107,255,0.42);}")
        lay.addWidget(self.tb, 1)

        self.lbl_hint = QLabel(L(
            "口径说明：Pi 官方没有公开「全网节点总数」的接口（主网 Horizon 的 /peers、/info、/quorum "
            "都是 404），链上账本也不记录验证者名单。这里统计的是本机 Pi Core 实际连到／知道的对端节点，"
            "是全网规模的下限；在多台机器上分别采集后取并集，可以逐步逼近全网数量。",
            "Method: Pi publishes no total-node-count API (mainnet Horizon /peers, /info and /quorum "
            "all return 404), and the ledger does not record validators. What is counted here is the "
            "set of peers this machine's Pi Core actually talks to or knows about, so it is a lower "
            "bound; merging collections from several machines converges toward the real total."))
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet("font-size:11.5px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_hint)

        self.refresh_view()
        if not self.data.get("ok"):
            self.start_probe()

    def refresh(self, d=None):
        try:
            self.refresh_view()
        except Exception:  # noqa: BLE001
            pass

    def start_probe(self):
        if self._thread is not None and self._thread.isRunning():
            return
        self.lbl_meta.setText(L("正在采集…（docker exec 读取 Core 管理口）",
                                "Collecting… (docker exec reads the Core admin port)"))
        self._thread = ProbeThread()
        self._thread.done.connect(self._on_probe)
        self._thread.start()

    def _on_probe(self, d):
        self.data = d or {}
        self.refresh_view()

    def shutdown(self):
        """v106：面板关闭前等采集线程收尾，避免 QThread 未结束就被销毁导致闪退。"""
        th = self._thread
        if th is None:
            return
        try:
            th.done.disconnect()
        except Exception:  # noqa: BLE001
            pass
        try:
            if th.isRunning():
                th.wait(6000)
        except Exception:  # noqa: BLE001
            pass

    def filtered(self):
        rows = self.rows
        t = self.edit.text().strip()
        if not t:
            return rows
        return [r for r in rows if t in r["addr"] or t in r["id"] or t in r["ver"]
                or t.lower() in r["dir"] or t in r["state"]]

    def refresh_view(self, *_):
        d = self.data or {}
        if not d.get("ok"):
            self.lbl_meta.setText(L("未取到节点数据：%s", "No node data: %s")
                                  % (L(d.get("err") or "还没有采集过", "not collected yet")
                                     if not d.get("err") else d.get("err")))
            self.rows = []
            for k in self.tiles:
                self.tiles[k].setText("--")
            self._fill([])
            return
        self.lbl_meta.setText(
            (L("观测点：本机 core（容器 %s）　｜　网络：%s　｜　状态：%s　｜　账本 %s　｜　协议 %s　｜　"
               "启动 %s　｜　采集时间 %s",
               "Observer: local core (container %s)　｜　network: %s　｜　state: %s　｜　"
               "ledger %s　｜　protocol %s　｜　started %s　｜　collected %s")) % (
                d.get("container") or "--", d.get("network") or "--", d.get("state") or "--",
                fmt_n(d.get("ledger")), d.get("protocol") or "--",
                (d.get("started") or "--").replace("-", "-"),
                d.get("time") or "--"))
        self.tiles["uniq"].setText(L("%s 个（已排除本机内网 %s）", "%s (local LAN %s excluded)") % (
            fmt_n(d.get("uniq_ip")), fmt_n(d.get("local_n"))))
        self.tiles["auth"].setText(L("%s（入 %s / 出 %s）", "%s (in %s / out %s)") % (
            fmt_n(d.get("auth_n")), fmt_n(d.get("auth_in")), fmt_n(d.get("auth_out"))))
        self.tiles["pend"].setText(fmt_n(d.get("pend_n")))
        self.tiles["q"].setText(fmt_n(d.get("q_nodes")))
        self.tiles["ledger"].setText(fmt_n(d.get("ledger")))
        self.rows = d.get("rows") or []
        self._fill(self.filtered())

    def _fill(self, rows):
        self.tb.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["addr"], L(r["dir"], _DIR_EN.get(r["dir"], r["dir"])),
                    L(r["state"], _STATE_EN.get(r["state"], r["state"])),
                    r["id"] or "--", r["ver"] or "--",
                    ("--" if r["lat"] is None else str(r["lat"])),
                    L(r.get("note") or "", _NOTE_EN.get(r.get("note") or "", ""))]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j >= 1:
                    it.setTextAlignment(Qt.AlignCenter)
                if j == 2 and r["state"] == "已认证":
                    it.setForeground(QColor(C_GREEN))
                self.tb.setItem(i, j, it)

    def export_csv(self):
        rows = self.filtered()
        if not rows:
            QMessageBox.information(self, L("没有数据", "No data"),
                                    L("当前没有可导出的对端记录。", "No peer records to export."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, L("导出节点对端", "Export node peers"),
            os.path.join(os.path.expanduser("~"), "Pi-node-peers.csv"),
            L("CSV 文件 (*.csv)", "CSV files (*.csv)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow([L(c[1], c[3]) for c in self.COLS])
                for r in rows:
                    w.writerow([r["addr"], L(r["dir"], _DIR_EN.get(r["dir"], r["dir"])),
                                L(r["state"], _STATE_EN.get(r["state"], r["state"])),
                                r["id"], r["ver"], r["lat"]])
            QMessageBox.information(self, L("已导出", "Exported"),
                                    L("已保存到：\n%s", "Saved to:\n%s") % path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, L("导出失败", "Export failed"), str(e))
