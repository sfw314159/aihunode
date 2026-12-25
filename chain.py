"""链上账本模块（v104）
—— Pi 主网账本的每日抽样映射/支付记录：可浏览、可查询、带两张趋势图。
数据文件：chain_daily.json（与本程序同目录，或打包进 exe）
"""

import csv
import json
import os
import re
import datetime as dt
import sys
import urllib.request

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import i18n
try:  # 自动采集官方账本（官方区块浏览器背后的 Horizon 开放接口）
    import pi_ledger
except Exception:  # noqa: BLE001
    pi_ledger = None


def L(zh, en):
    """界面双语：EN 模式显示英文，中文模式显示中文。"""
    try:
        return en if i18n.is_en() else zh
    except Exception:  # noqa: BLE001
        return zh

C_TEXT = "#e8e2ff"
C_DIM = "#8d84a8"
C_LINE = "#3a2c63"
C_PURPLE = "#8b6bff"
C_GREEN = "#4be0a0"
C_GOLD = "#ffc247"
C_BLUE = "#5ac8fa"
C_PINK = "#ff6fae"

DATA_NAME = "chain_daily.json"
HORIZON = "https://api.mainnet.minepi.com/"

COLS = [
    ("d", "日期", 108, "s", "Date"),
    ("cbb_n", "映射笔数", 96, "n", "Mapped tx"),
    ("cbb_v", "映射 Pi", 118, "v", "Mapped Pi"),
    ("pay_n", "支付笔数", 96, "n", "Payments"),
    ("pay_v", "支付 Pi", 118, "v", "Paid Pi"),
    ("claim_n", "领取笔数", 96, "n", "Claims"),
    ("acc_n", "新账户", 82, "n", "New accounts"),
]


# ---------------- 数据 ----------------
def _dirs():
    ds = []
    try:
        if getattr(sys, "frozen", False):
            ds.append(os.path.dirname(sys.executable))
            ds.append(getattr(sys, "_MEIPASS", "") or "")
    except Exception:  # noqa: BLE001
        pass
    ds.append(os.path.dirname(os.path.abspath(__file__)))
    out = []
    for d in ds:
        if d and d not in out:
            out.append(d)
    return out


def data_path():
    for d in _dirs():
        p = os.path.join(d, DATA_NAME)
        if os.path.isfile(p):
            return p
    return os.path.join(_dirs()[0], DATA_NAME)


KEEP_NAME = "chain_keep.json"
KEEP_OPTS = ((30, "保留 30 天", "Keep 30d"), (90, "保留 90 天", "Keep 90d"),
             (365, "保留 1 年", "Keep 1y"), (0, "全部保留", "Keep all"))
KEEP_FLOOR = "2025-02-20"          # Pi 主网开放日，比它更早没有数据


def keep_path():
    return os.path.join(_dirs()[0], KEEP_NAME)


def load_keep():
    try:
        with open(keep_path(), "r", encoding="utf-8") as f:
            v = int((json.load(f) or {}).get("days", 30))
        return v if v in (0, 30, 90, 365) else 30
    except Exception:  # noqa: BLE001
        return 30


def save_keep(days):
    try:
        with open(keep_path(), "w", encoding="utf-8") as f:
            json.dump({"days": int(days)}, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


def trim_file(keep_days):
    """按保留窗口删掉更早的日行并写回；keep_days=0 表示只按主网开放日截断。"""
    p = data_path()
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:  # noqa: BLE001
        return 0
    daily = sorted((raw.get("daily") or []), key=lambda r: str(r.get("d") or ""))
    daily = [r for r in daily if str(r.get("d") or "") >= KEEP_FLOOR]
    keep = len(daily) if not keep_days else min(keep_days, len(daily))
    cut = len(daily) - keep
    if cut <= 0:
        return 0
    raw["daily"] = daily[cut:]
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return 0
    _CACHE["d"] = None
    return cut


_CACHE = {"p": None, "m": 0.0, "d": None}


def load():
    p = data_path()
    try:
        m = os.path.getmtime(p)
    except Exception:  # noqa: BLE001
        m = 0.0
    c = _CACHE
    if c["d"] is not None and c["p"] == p and c["m"] == m:
        return c["d"]
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:  # noqa: BLE001
        return {"meta": {}, "daily": []}
    daily = []
    for r in raw.get("daily") or []:
        try:
            daily.append({
                "d": str(r.get("d") or "")[:10],
                "cbb_n": int(float(r.get("cbb_n") or 0)),
                "cbb_v": float(r.get("cbb_v") or 0),
                "pay_n": int(float(r.get("pay_n") or 0)),
                "pay_v": float(r.get("pay_v") or 0),
                "claim_n": int(float(r.get("claim_n") or 0)),
                "acc_n": int(float(r.get("acc_n") or 0)),
            })
        except Exception:  # noqa: BLE001
            continue
    daily = [r for r in daily if r["d"]]
    daily.sort(key=lambda x: x["d"])
    out = {"meta": raw.get("meta") or {}, "daily": daily}
    c["p"], c["m"], c["d"] = p, m, out
    return out


def summary():
    """给主界面卡片用的一行摘要。"""
    d = load()
    rows = d["daily"]
    if not rows:
        return {"ok": False, "days": 0}
    last = rows[-1]
    n = len(rows)
    tot_cbb = sum(r["cbb_n"] for r in rows)
    tot_cbb_v = sum(r["cbb_v"] for r in rows)
    tot_pay_v = sum(r["pay_v"] for r in rows)
    return {
        "ok": True,
        "days": n,
        "last": last,
        "avg_cbb": tot_cbb / n,
        "avg_cbb_v": tot_cbb_v / n,
        "avg_pay_v": tot_pay_v / n,
    }


def fmt_n(v):
    try:
        return "{:,}".format(int(round(float(v))))
    except Exception:  # noqa: BLE001
        return "--"


def fmt_pi(v):
    try:
        v = float(v)
    except Exception:  # noqa: BLE001
        return "--"
    _en = False
    try:
        _en = bool(i18n.is_en())
    except Exception:  # noqa: BLE001
        _en = False
    if _en:
        if abs(v) >= 1e8:
            return "%.2fB" % (v / 1e8)
        if abs(v) >= 1e6:
            return "%.2fM" % (v / 1e6)
        if abs(v) >= 1e4:
            return "%.1fK" % (v / 1e4)
        return "%.0f" % v
    if abs(v) >= 1e8:
        return "%.2f 亿" % (v / 1e8)
    if abs(v) >= 1e4:
        return "%.1f 万" % (v / 1e4)
    return "%.0f" % v


# ---------------- 趋势图 ----------------
class TrendChart(QWidget):
    """一张双轴趋势图：柱=笔数，线=金额。纯 QPainter 自绘，不依赖 matplotlib。"""

    def __init__(self, title, key_n, key_v, lab_n, lab_v, c_bar=C_PURPLE, c_line=C_GOLD, parent=None):
        super().__init__(parent)
        self.title = title
        self.key_n = key_n
        self.key_v = key_v
        self.lab_n = lab_n
        self.lab_v = lab_v
        self.c_bar = QColor(c_bar)
        self.c_line = QColor(c_line)
        self.rows = []
        self.hover = -1
        self._bars = []
        self.setMinimumHeight(196)
        self.setMouseTracking(True)

    def set_rows(self, rows):
        self.rows = list(rows or [])
        self.hover = -1
        self.update()

    def mouseMoveEvent(self, ev):
        x = ev.position().x()
        idx = -1
        for i, (cx, w) in enumerate(self._bars):
            if abs(x - cx) <= max(w / 2.0, 9):
                idx = i
                break
        if idx != self.hover:
            self.hover = idx
            self.update()
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev):
        if self.hover != -1:
            self.hover = -1
            self.update()
        super().leaveEvent(ev)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        W, H = self.width(), self.height()
        p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, 0))

        # 背景
        bg = QLinearGradient(0, 0, 0, H)
        bg.setColorAt(0.0, QColor(30, 21, 55, 190))
        bg.setColorAt(1.0, QColor(18, 13, 34, 190))
        p.setPen(QPen(QColor(C_LINE), 1))
        p.setBrush(QBrush(bg))
        p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), 12, 12)

        f = QFont("Microsoft YaHei UI")
        f.setPointSize(9)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QPen(QColor(C_TEXT)))
        p.drawText(QRectF(14, 8, W - 28, 20), Qt.AlignLeft | Qt.AlignVCenter, self.title)

        # 图例
        f2 = QFont("Microsoft YaHei UI")
        f2.setPointSize(8)
        p.setFont(f2)
        lx = W - 210
        p.setBrush(QBrush(self.c_bar))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(lx, 15, 9, 9), 2, 2)
        p.setPen(QPen(QColor(C_DIM)))
        p.drawText(QRectF(lx + 14, 10, 78, 18), Qt.AlignLeft | Qt.AlignVCenter, self.lab_n)
        p.setPen(QPen(self.c_line, 2))
        p.drawLine(QPointF(lx + 96, 19.5), QPointF(lx + 114, 19.5))
        p.setPen(QPen(QColor(C_DIM)))
        p.drawText(QRectF(lx + 118, 10, 90, 18), Qt.AlignLeft | Qt.AlignVCenter, self.lab_v)

        rows = self.rows
        plot = QRectF(62, 34, max(W - 62 - 58, 10), max(H - 34 - 26, 10))
        if not rows:
            p.setPen(QPen(QColor(C_DIM)))
            p.setFont(QFont("Microsoft YaHei UI", 10))
            p.drawText(plot, Qt.AlignCenter, L("查询结果为空", "No results"))
            p.end()
            return

        max_n = max(float(r[self.key_n]) for r in rows) or 1.0
        max_v = max(float(r[self.key_v]) for r in rows) or 1.0
        max_n *= 1.08
        max_v *= 1.08

        # 网格 + 左右刻度
        f3 = QFont("Microsoft YaHei UI")
        f3.setPointSize(7.5)
        p.setFont(f3)
        for k in range(4):
            y = plot.bottom() - plot.height() * k / 3.0
            p.setPen(QPen(QColor(58, 44, 99, 170), 1, Qt.DashLine))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QPen(QColor(C_DIM)))
            p.drawText(QRectF(2, y - 9, 56, 18), Qt.AlignRight | Qt.AlignVCenter,
                       fmt_pi(max_n * k / 3.0) if max_n >= 1e4 else "%d" % (max_n * k / 3.0))
            p.drawText(QRectF(plot.right() + 4, y - 9, 54, 18), Qt.AlignLeft | Qt.AlignVCenter,
                       fmt_pi(max_v * k / 3.0))

        n = len(rows)
        step = plot.width() / n
        bw = min(20.0, max(3.0, step * 0.58))
        self._bars = []

        # 柱子
        for i, r in enumerate(rows):
            cx = plot.left() + step * (i + 0.5)
            h = plot.height() * (float(r[self.key_n]) / max_n)
            rect = QRectF(cx - bw / 2.0, plot.bottom() - h, bw, max(h, 1.5))
            g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            c0 = QColor(self.c_bar)
            c0.setAlpha(240)
            c1 = QColor(self.c_bar)
            c1.setAlpha(60)
            g.setColorAt(0.0, c0)
            g.setColorAt(1.0, c1)
            p.setBrush(QBrush(g))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(rect, 3, 3)
            self._bars.append((cx, bw))

        # 金额折线
        pen = QPen(self.c_line, 2.2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        pts = []
        for i, r in enumerate(rows):
            cx = plot.left() + step * (i + 0.5)
            cy = plot.bottom() - plot.height() * (float(r[self.key_v]) / max_v)
            pts.append(QPointF(cx, cy))
        for a, b in zip(pts, pts[1:]):
            p.drawLine(a, b)
        for i, pt in enumerate(pts):
            rad = 3.2 if i != self.hover else 5.0
            p.setBrush(QBrush(self.c_line if i != self.hover else QColor("#ffffff")))
            p.setPen(QPen(QColor("#2a1c4d"), 1))
            p.drawEllipse(pt, rad, rad)

        # 日期刻度
        p.setPen(QPen(QColor(C_DIM)))
        every = max(1, int(round(n / 7.0)))
        for i, r in enumerate(rows):
            if i % every and i != n - 1:
                continue
            cx = plot.left() + step * (i + 0.5)
            p.drawText(QRectF(cx - 26, plot.bottom() + 4, 52, 16), Qt.AlignCenter, r["d"][5:])

        # 悬停提示
        if 0 <= self.hover < n:
            r = rows[self.hover]
            cx = self._bars[self.hover][0]
            p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.DashLine))
            p.drawLine(QPointF(cx, plot.top()), QPointF(cx, plot.bottom()))
            txt = "%s    %s %s    %s %s Pi" % (
                r["d"], self.lab_n, fmt_n(r[self.key_n]), self.lab_v, fmt_n(r[self.key_v]))
            f4 = QFont("Microsoft YaHei UI")
            f4.setPointSize(8)
            p.setFont(f4)
            w = p.fontMetrics().horizontalAdvance(txt) + 20
            bx = min(max(cx - w / 2.0, 4), W - w - 4)
            box = QRectF(bx, 6, w, 22)
            p.setBrush(QBrush(QColor(12, 8, 26, 235)))
            p.setPen(QPen(QColor(C_PURPLE), 1))
            p.drawRoundedRect(box, 7, 7)
            p.setPen(QPen(QColor(C_TEXT)))
            p.drawText(box, Qt.AlignCenter, txt)
        p.end()


# ---------------- 查询解析 ----------------
_FIELDS = [
    ("映射金额", "cbb_v"), ("映射量", "cbb_v"), ("映射", "cbb_n"),
    ("支付金额", "pay_v"), ("支付额", "pay_v"), ("支付", "pay_n"),
    ("领取", "claim_n"), ("新账户", "acc_n"), ("新增账户", "acc_n"),
]


def parse_cond(text):
    """解析 '映射>10000' / '支付金额>2000万' 这类条件，返回 (字段, 运算符, 数值) 或 None。"""
    t = (text or "").replace(" ", "")
    if not t:
        return None
    for op in (">=", "<=", ">", "<", "="):
        if op in t:
            left, right = t.split(op, 1)
            field = None
            for name, key in _FIELDS:
                if left.startswith(name) or left == name:
                    field = key
                    break
            if not field:
                return None
            mul = 1.0
            if right.endswith("亿"):
                mul, right = 1e8, right[:-1]
            elif right.endswith("万"):
                mul, right = 1e4, right[:-1]
            try:
                val = float(right) * mul
            except Exception:  # noqa: BLE001
                return None
            return (field, op, val)
    return None


def _hit(value, op, num):
    try:
        v = float(value)
    except Exception:  # noqa: BLE001
        return False
    if op == ">":
        return v > num
    if op == ">=":
        return v >= num
    if op == "<":
        return v < num
    if op == "<=":
        return v <= num
    return abs(v - num) < 1e-6


_DATE_RE = re.compile(r"^(\d{4}-)?(\d{1,2})-(\d{1,2})$")


def parse_date_q(text):
    """把 12-1 / 2026-12-1 / 12/1 解析成 (年 或 None, 月, 日)；不是日期返回 None。"""
    t = (text or "").strip().replace("/", "-")
    m = _DATE_RE.match(t)
    if not m:
        return None
    try:
        y = int(m.group(1)[:-1]) if m.group(1) else None
        return (y, int(m.group(2)), int(m.group(3)))
    except Exception:  # noqa: BLE001
        return None


def _zero_row(day):
    return {"d": day, "cbb_n": 0, "cbb_v": 0.0, "pay_n": 0, "pay_v": 0.0,
            "claim_n": 0, "acc_n": 0, "zero": True}


def fill_gaps(rows):
    """把首尾之间缺失的日期补成 0 值行，让图上每个自然日都有点。不外推未来。"""
    rows = [r for r in rows if r.get("d")]
    if len(rows) < 2:
        return rows
    rows = sorted(rows, key=lambda r: r["d"])
    by_day = {r["d"]: r for r in rows}
    d0 = dt.date.fromisoformat(rows[0]["d"])
    d1 = dt.date.fromisoformat(rows[-1]["d"])
    out = []
    cur = d0
    while cur <= d1:
        key = cur.isoformat()
        out.append(by_day.get(key) or _zero_row(key))
        cur += dt.timedelta(days=1)
    return out


def stale_days(daily):
    """本地最后一天之后还有几天没采到（UTC 口径，按"昨天"为应有最新）。"""
    try:
        if not daily:
            return 0
        last = dt.date.fromisoformat(daily[-1]["d"])
        return max(0, (dt.datetime.now(dt.timezone.utc).date() - last).days - 1)
    except Exception:  # noqa: BLE001
        return 0


# ---------------- 明细面板 ----------------
class _SyncThread(QThread):
    """后台采集官方账本，不阻塞界面。"""
    done = Signal(dict, str)
    fail = Signal(str)

    def __init__(self, parent, net="mainnet", days=1, pages=60):
        super().__init__(parent)
        self.net = net
        self.days = days
        self.pages = pages

    def run(self):
        try:
            res, path = pi_ledger.run(self.net, self.days, self.pages, mirror=True)
            self.done.emit(res, path)
        except Exception as e:  # noqa: BLE001
            self.fail.emit(str(e)[:200])


class ChainPane(QWidget):
    want_size = (1180, 800)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.data = load()
        self._span = 0            # 0 = 全部
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(9)

        # 说明
        self.lbl_meta = QLabel("")
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_meta)

        # 工具条：查询 + 天数 + 按钮
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(L(
            "查询：11-13 / 2026-11-13；或 映射>10000、支付金额>2000万",
            "Query: 11-13 / 2026-11-13, or mapped>10000, paid>20000000"))
        self.edit.setClearButtonEnabled(True)
        self.edit.setFixedHeight(32)
        self.edit.setStyleSheet(
            "QLineEdit{background:#180f2e;border:1px solid #4a3373;border-radius:9px;"
            "color:#e8e2ff;font-size:13px;padding:0 10px;}"
            "QLineEdit:focus{border-color:#8b6bff;}")
        self.edit.textChanged.connect(self.refresh_view)
        bar.addWidget(self.edit, 3)

        self.btns = {}
        _SP = ((0, "全部", "All"), (7, "近 7 天", "Last 7d"), (30, "近 30 天", "Last 30d"),
               (90, "近 90 天", "Last 90d"), (180, "近 180 天", "Last 180d"),
               (365, "近 1 年", "Last 1y"))
        for key, name, name_en in _SP:
            b = QPushButton(L(name, name_en))
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:rgba(110,84,180,0.16);color:#cfc6ec;border:1px solid #3a2c63;"
                "border-radius:9px;font-size:12.5px;padding:0 12px;}"
                "QPushButton:checked{background:rgba(139,107,255,0.45);color:#fff;border-color:#8b6bff;}")
            b.clicked.connect(lambda _=False, k=key: self._set_span(k))
            self.btns[key] = b
            bar.addWidget(b)
        self.btns[0].setChecked(True)

        b_exp = QPushButton(L("导出 CSV", "Export CSV"))
        b_exp.setFixedHeight(32)
        b_exp.setCursor(Qt.PointingHandCursor)
        b_exp.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:12.5px;"
            "font-weight:700;padding:0 12px;}"
            "QPushButton:hover{background:#5b3aa8;border-color:#9a74f0;color:#fff;}")
        b_exp.clicked.connect(self.export_csv)
        bar.addWidget(b_exp)

        b_rel = QPushButton(L("重载数据", "Reload"))
        b_rel.setFixedHeight(32)
        b_rel.setCursor(Qt.PointingHandCursor)
        b_rel.setStyleSheet(
            "QPushButton{background:transparent;color:#cfc6ec;border:1px solid #3a2c63;"
            "border-radius:9px;font-size:12.5px;padding:0 12px;}"
            "QPushButton:hover{color:#fff;border-color:#8b6bff;}")
        b_rel.clicked.connect(self.reload)
        bar.addWidget(b_rel)

        b_net = QPushButton(L("主网状态", "Mainnet status"))
        b_net.setFixedHeight(32)
        b_net.setCursor(Qt.PointingHandCursor)
        b_net.setStyleSheet(
            "QPushButton{background:transparent;color:#cfc6ec;border:1px solid #3a2c63;"
            "border-radius:9px;font-size:12.5px;padding:0 12px;}"
            "QPushButton:hover{color:#fff;border-color:#8b6bff;}")
        b_net.clicked.connect(self.check_net)
        bar.addWidget(b_net)

        self.b_keep = QPushButton(L("保留 30 天", "Keep 30d"))
        self.b_keep.setFixedHeight(32)
        self.b_keep.setCursor(Qt.PointingHandCursor)
        self.b_keep.setStyleSheet(
            "QPushButton{background:transparent;color:#cfc6ec;border:1px solid #3a2c63;"
            "border-radius:9px;font-size:12.5px;padding:0 12px;}"
            "QPushButton:hover{color:#fff;border-color:#8b6bff;}")
        self._keep = load_keep()
        self._keep_txt()
        self.b_keep.setToolTip(L(
            "本地只保留这些天的账本数据，超出的在每天自动更新时清除；点一下切换 30 天 / 90 天 / 1 年 / 全部",
            "How many days of ledger data to keep locally; older rows are purged on the daily update"))
        self.b_keep.clicked.connect(self._cycle_keep)
        bar.addWidget(self.b_keep)

        self.b_sync = QPushButton(L("同步官方账本", "Sync official ledger"))
        self.b_sync.setFixedHeight(32)
        self.b_sync.setCursor(Qt.PointingHandCursor)
        self.b_sync.setToolTip(L(
            "自动从 Pi 官方 Horizon 接口（api.mainnet.minepi.com）采集最近的操作，按天汇总写入面板",
            "Auto-collect recent operations from official Horizon API and aggregate by day"))
        self.b_sync.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1c6b4e,stop:1 #2a9d6f);"
            "color:#eafff5;border:1px solid #37c48c;border-radius:9px;font-size:12.5px;"
            "font-weight:700;padding:0 12px;}"
            "QPushButton:hover{background:#2a9d6f;border-color:#5ee0ab;color:#fff;}"
            "QPushButton:disabled{background:#243a33;color:#8d84a8;border-color:#3a2c63;}")
        self.b_sync.clicked.connect(self.sync_official)
        bar.addWidget(self.b_sync)
        lay.addLayout(bar)

        # 统计条
        self.tiles = {}
        tiles = QHBoxLayout()
        tiles.setSpacing(9)
        for key, name in (("days", L("区间天数", "Days")),
                          ("cbb_n", L("映射合计笔数", "Mapped total")),
                          ("cbb_v", L("映射合计 Pi", "Mapped Pi total")),
                          ("pay_n", L("支付合计笔数", "Payments total")),
                          ("pay_v", L("支付合计 Pi", "Paid Pi total"))):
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
            v.setStyleSheet("font-size:16px;font-weight:800;color:%s;border:0;" % C_TEXT)
            bl.addWidget(t)
            bl.addWidget(v)
            tiles.addWidget(box, 1)
            self.tiles[key] = v
        lay.addLayout(tiles)

        # 两张图
        self.ch_map = TrendChart(L("每日映射（下发可领余额）", "Daily mapping (claimable balance)"),
                                 "cbb_n", "cbb_v", L("映射笔数", "mapped"), L("金额 Pi", "Pi amount"),
                                 C_PURPLE, C_GOLD)
        self.ch_pay = TrendChart(L("每日支付（Payment 操作）", "Daily payments (Payment ops)"),
                                 "pay_n", "pay_v", L("支付笔数", "payments"), L("金额 Pi", "Pi amount"),
                                 C_BLUE, C_PINK)
        lay.addWidget(self.ch_map)
        lay.addWidget(self.ch_pay)

        # 明细表
        self.tb = QTableWidget(0, len(COLS))
        self.tb.setHorizontalHeaderLabels([L(c[1], c[4]) for c in COLS])
        self.tb.verticalHeader().setVisible(False)
        self.tb.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tb.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tb.setAlternatingRowColors(True)
        self.tb.setShowGrid(False)
        self.tb.setMinimumHeight(190)
        self.tb.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tb.setStyleSheet(
            "QTableWidget{background:#150f28;border:1px solid #3a2c63;border-radius:10px;"
            "color:#ded8f5;font-size:12.5px;alternate-background-color:#1a1233;}"
            "QHeaderView::section{background:#221741;color:#b6a9d8;border:0;padding:6px 4px;"
            "font-size:12px;font-weight:700;}"
            "QTableWidget::item:selected{background:rgba(139,107,255,0.42);}")
        for i, c in enumerate(COLS):
            self.tb.setColumnWidth(i, c[2])
        self.tb.cellDoubleClicked.connect(self._row_detail)
        lay.addWidget(self.tb, 1)

        self.lbl_hint = QLabel(L(
            "口径：主网每天约 8,640 个账本，每天均匀抽 %s 个账本取样并折算为全天（仅计转账、可领取余额、开户等经典操作，合约调用不计入）；UTC 日切。"
            "覆盖 2025-02-20 主网开放至今，输入 10-10 或 2026-10-10 可直接查历史。双击某一行可看当日摘要。"
            "软件开着时每天 23:59 自动采集并更新；本地只保留所选窗口内的数据，超出部分自动清除。",
            "Method: ~8,640 ledgers per day; %s ledgers sampled evenly each day, scaled to full-day (classic ops only: payments, claimable balances, accounts; contract calls excluded); "
            "full-day totals; UTC day boundary. Covers 2025-02-20 (Open Network launch) to now. "
            "Type 10-10 or 2026-10-10 to look up history. Double-click a row for that day's summary."))
        _pd = int((self.data.get("meta") or {}).get("per_day") or 6)
        self.lbl_hint.setText(self.lbl_hint.text().replace("%s", str(_pd)))
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet("font-size:11.5px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_hint)

        self.refresh_view()

        # V1.66.6：每天 23:59 自动采集一次，并清除超出保留窗口的旧数据
        try:
            trim_file(self._keep)
        except Exception:  # noqa: BLE001
            pass
        self._auto = QTimer(self)
        self._auto.setSingleShot(True)
        self._auto.timeout.connect(self._auto_tick)
        self._schedule_next()

    # ---- 保留窗口
    def _keep_txt(self):
        for k, zh, en in KEEP_OPTS:
            if k == self._keep:
                self.b_keep.setText(L(zh, en))
                return
        self.b_keep.setText(L("保留 30 天", "Keep 30d"))

    def _cycle_keep(self):
        keys = [k for k, _z, _e in KEEP_OPTS]
        try:
            i = keys.index(self._keep)
        except ValueError:
            i = 0
        self._keep = keys[(i + 1) % len(keys)]
        save_keep(self._keep)
        self._keep_txt()
        cut = trim_file(self._keep)
        if cut:
            self.reload()
        self.refresh_view()

    # ---- 每天 23:59 自动更新
    def _schedule_next(self):
        try:
            now = dt.datetime.now()
            nxt = now.replace(hour=23, minute=59, second=0, microsecond=0)
            if nxt <= now:
                nxt += dt.timedelta(days=1)
            ms = int((nxt - now).total_seconds() * 1000) + 1500
            self._auto.start(max(1000, min(ms, 2147483647)))
        except Exception:  # noqa: BLE001
            pass

    def _auto_tick(self):
        self._schedule_next()
        cut = 0
        try:
            cut = trim_file(self._keep)
        except Exception:  # noqa: BLE001
            pass
        self.auto_sync()
        if cut:
            self.reload()

    def auto_sync(self):
        """每天 23:59 的自动采集：补最近两天，再按保留窗口清理。"""
        if pi_ledger is None:
            return
        th = getattr(self, "_sync_th", None)
        if th is not None and th.isRunning():
            return
        self._auto_mode = True
        self.b_sync.setEnabled(False)
        self.b_sync.setText(L("自动采集中…", "Auto syncing…"))
        self.lbl_meta.setStyleSheet("font-size:12px;color:#5ac8fa;")
        self.lbl_meta.setText(L("每天 23:59 自动更新中：正在采集官方账本最近两天…",
                                "Daily 23:59 auto-update: collecting last 2 days…"))
        th = _SyncThread(self, "mainnet", 2, 60)
        self._sync_th = th
        th.done.connect(self._sync_done)
        th.fail.connect(self._sync_fail)
        th.start()

    # ---- 数据
    def refresh(self, d=None):
        """DetailWindow 统一调用的刷新入口（d 用不到，账本数据来自本地文件）。"""
        try:
            if not self.data.get("daily"):
                self.data = load()
            self.refresh_view()
        except Exception:  # noqa: BLE001
            pass

    def reload(self):
        self.data = load()
        self.refresh_view()

    # ---- 自动采集官方账本
    def sync_official(self):
        if pi_ledger is None:
            QMessageBox.warning(self, L("同步官方账本", "Sync official ledger"),
                                L("采集模块未随程序打包，请用源码目录的 pi_ledger.py 手动执行。",
                                  "Collector module is missing from this build."))
            return
        if getattr(self, "_sync_th", None) is not None and self._sync_th.isRunning():
            return
        self.b_sync.setEnabled(False)
        self.b_sync.setText(L("采集中…", "Syncing…"))
        self.lbl_meta.setStyleSheet("font-size:12px;color:#5ac8fa;")
        self.lbl_meta.setText(L("正在从官方 Horizon 接口采集最近操作（约 1~3 分钟，可继续用其他功能）…",
                                "Collecting from official Horizon API (1-3 min)…"))
        th = _SyncThread(self, "mainnet", 1, 60)
        self._sync_th = th
        th.done.connect(self._sync_done)
        th.fail.connect(self._sync_fail)
        th.start()

    def _sync_done(self, res, path):
        self.b_sync.setEnabled(True)
        self.b_sync.setText(L("同步官方账本", "Sync official ledger"))
        cut = 0
        try:
            cut = trim_file(self._keep)
        except Exception:  # noqa: BLE001
            pass
        if cut:
            try:
                self.main.statusBar().showMessage(
                    L("已按保留窗口清除 %d 天旧数据", "Purged %d old rows by retention") % cut, 8000)
            except Exception:  # noqa: BLE001
                pass
        self.reload()
        self.lbl_meta.setStyleSheet("font-size:12px;color:#4be0a0;")
        txt = L("已同步官方账本：%d 笔操作，%s ~ %s，折算系数 %s×，写入 %s",
                "Synced: %d ops, %s ~ %s, factor %sx, saved to %s") % (
            res.get("ops", 0), (res.get("op_range") or ["", ""])[0],
            (res.get("op_range") or ["", ""])[1], res.get("factor", 1), path)
        self.lbl_meta.setText(txt)
        try:
            self.main.statusBar().showMessage(txt, 8000)
        except Exception:  # noqa: BLE001
            pass

    def _sync_fail(self, msg):
        self.b_sync.setEnabled(True)
        self.b_sync.setText(L("同步官方账本", "Sync official ledger"))
        self.lbl_meta.setStyleSheet("font-size:12px;color:#e8a33d;")
        self.lbl_meta.setText(L("同步失败：%s（网络到不了官方接口时，可先到「专网设置」启用 Pi 云端通路）",
                                "Sync failed: %s") % msg)

    def _set_span(self, k):
        self._span = k
        for key, b in self.btns.items():
            b.setChecked(key == k)
        self.refresh_view()

    def _base_rows(self):
        rows = self.data["daily"]
        if self._span and len(rows) > self._span:
            rows = rows[-self._span:]
        return fill_gaps(rows)

    def filtered(self):
        rows = self._base_rows()
        text = self.edit.text().strip()
        if not text:
            return rows
        cond = parse_cond(text)
        if cond:
            return [r for r in rows if _hit(r[cond[0]], cond[1], cond[2])]
        pd = parse_date_q(text)
        if pd:
            y, mo, da = pd
            key = "%02d-%02d" % (mo, da)
            pool = fill_gaps(self.data["daily"])
            out = [r for r in pool if r["d"][5:] == key and (y is None or r["d"][:4] == str(y))]
            return out
        t = text.replace("/", "-")
        out = [r for r in rows if t in r["d"] or t in r["d"][5:]]
        if out:
            return out
        # 也支持按格式化后的数字搜
        def anynum(r):
            return any(text.replace(",", "") in fmt_n(r[c[0]]) for c in COLS if c[0] != "d")
        return [r for r in rows if anynum(r)]

    # ---- 视图
    def refresh_view(self, *_):
        rows = self.filtered()
        meta = self.data.get("meta") or {}
        self.lbl_meta.setText(
            (L("数据源：%s　｜　抽样 %s 个账本（每 %s 块抽 1）　｜　覆盖 %s 天（%s ~ %s）　｜　"
               "链上最新账本 %s　｜　更新时间 %s",
               "Source: %s　｜　sampled %s ledgers (1 in %s)　｜　covers %s days (%s ~ %s)　｜　"
               "latest on-chain ledger %s　｜　updated %s")) % (
                L(meta.get("source") or "Pi 主网 Horizon", meta.get("source_en") or "Pi mainnet Horizon"),
                fmt_n(meta.get("sampled") or 0),
                meta.get("factor") or "--",
                fmt_n(len(self.data["daily"])),
                (self.data["daily"][0]["d"] if self.data["daily"] else "--"),
                (self.data["daily"][-1]["d"] if self.data["daily"] else "--"),
                fmt_n(meta.get("latest_ledger") or 0),
                meta.get("updated") or "--",
            ))

        daily_all = self.data["daily"]
        gap = stale_days(daily_all)
        if gap >= 1:
            self.lbl_meta.setText(self.lbl_meta.text() + L(
                "　｜　⚠ 数据止于 %s，其后 %d 天未采集（上游 Pi API 不可用）"
                % (daily_all[-1]["d"], gap),
                "　｜　⚠ stale: last %s, %d day(s) missing (upstream down)"
                % (daily_all[-1]["d"], gap)))
            self.lbl_meta.setStyleSheet("font-size:12px;color:#e8a33d;")
        if not rows and parse_date_q((self.edit.text() or "").strip()) and daily_all:
            self.lbl_meta.setText(L(
                "⚠ 查询 %s 无记录：本地仅覆盖 %s ~ %s%s"
                % ((self.edit.text() or "").strip(), daily_all[0]["d"], daily_all[-1]["d"],
                   ("，其后 %d 天上游断供未采到" % gap) if gap >= 1 else ""),
                "⚠ no record for %s: local covers %s ~ %s"
                % ((self.edit.text() or "").strip(), daily_all[0]["d"], daily_all[-1]["d"])))
            self.lbl_meta.setStyleSheet("font-size:12px;color:#e8a33d;")

        n = len(rows)
        self.tiles["days"].setText(L("%d 天" % n, "%d days" % n))
        for key in ("cbb_n", "cbb_v", "pay_n", "pay_v"):
            self.tiles[key].setText(fmt_pi(sum(r[key] for r in rows)) if key.endswith("_v")
                                    else fmt_n(sum(r[key] for r in rows)))

        self.ch_map.set_rows(rows)
        self.ch_pay.set_rows(rows)

        self.tb.setRowCount(n)
        for i, r in enumerate(rows):
            for j, c in enumerate(COLS):
                k, kind = c[0], c[3]
                txt = r["d"] if kind == "s" else (fmt_n(r[k]) if kind == "n" else fmt_pi(r[k]))
                it = QTableWidgetItem(txt)
                if kind == "s":
                    it.setTextAlignment(Qt.AlignCenter)
                else:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tb.setItem(i, j, it)
        self.tb.scrollToBottom()

    def _row_detail(self, row, _col):
        rows = self.filtered()
        if not (0 <= row < len(rows)):
            return
        r = rows[row]
        avg = (r["cbb_v"] / r["cbb_n"]) if r["cbb_n"] else 0
        QMessageBox.information(
            self, L("当日明细 %s", "Daily detail %s") % r["d"],
            (L("日期：%s（UTC 日切）\n\n"
               "映射下发：%s 笔，合计 %s Pi，单笔均值 %.1f Pi\n"
               "支付：%s 笔，合计 %s Pi\n"
               "领取：%s 笔\n新账户：%s 个\n\n"
               "说明：以上为抽样折算值，误差约 ±3~8%%。",
               "Date: %s (UTC boundary)\n\n"
               "Mapped: %s tx, %s Pi total, avg %.1f Pi/tx\n"
               "Paid: %s tx, %s Pi total\n"
               "Claims: %s\nNew accounts: %s\n\n"
               "Note: sampled and scaled; error about ±3~8%%.")) % (
                r["d"], fmt_n(r["cbb_n"]), fmt_n(r["cbb_v"]), avg,
                fmt_n(r["pay_n"]), fmt_n(r["pay_v"]), fmt_n(r["claim_n"]), fmt_n(r["acc_n"])))

    def export_csv(self):
        rows = self.filtered()
        if not rows:
            QMessageBox.information(self, L("没有数据", "No data"),
                                    L("当前查询结果为空，无可导出内容。",
                                      "The current query returned nothing to export."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, L("导出链上账本", "Export chain ledger"),
            os.path.join(os.path.expanduser("~"), "Pi-ledger_%s.csv" % rows[-1]["d"]),
            L("CSV 文件 (*.csv)", "CSV files (*.csv)"))
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow([L(c[1], c[4]) for c in COLS])
                for r in rows:
                    w.writerow([r["d"]] + [r[c[0]] for c in COLS[1:]])
            QMessageBox.information(self, L("已导出", "Exported"),
                                    L("已保存到：\n%s\n共 %d 行。", "Saved to:\n%s\n%d rows.") % (path, len(rows)))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, L("导出失败", "Export failed"), str(e))

    def check_net(self):
        try:
            req = urllib.request.Request(HORIZON, headers={"User-Agent": "PiNodeGuardian/1.0"})
            data = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "ignore")
            js = json.loads(data)
            led = js.get("core_latest_ledger") or js.get("history_latest_ledger") or 0
            meta = self.data.get("meta") or {}
            QMessageBox.information(
                self, L("主网状态", "Mainnet status"),
                (L("已连上 Pi 主网 API。\n\n链上最新账本：%s\n本地记录截至：%s（账本 %s）\n\n"
                   "本地记录为抽样结果，不会自动改写；如需更新，替换目录下的 %s 即可。",
                   "Connected to the Pi mainnet API.\n\nLatest on-chain ledger: %s\n"
                   "Local data up to: %s (ledger %s)\n\n"
                   "Local data is sampled and never rewritten automatically; to update it, "
                   "replace %s in the app folder.")) % (
                    fmt_n(led), meta.get("updated") or "--",
                    fmt_n(meta.get("latest_ledger") or 0), DATA_NAME))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(
                self, L("连不上主网", "Mainnet unreachable"),
                L("访问 %s 失败：\n%s\n\n这不影响本地账本的浏览和查询。",
                  "Request to %s failed:\n%s\n\nBrowsing and querying local data still works.")
                % (HORIZON, e))


def open_pane(main):
    """外部入口：打开账本窗口。"""
    try:
        main.open_window("chain", ChainPane, L("链上账本 详情", "Chain Ledger · Details"))
    except Exception as e:  # noqa: BLE001
        QMessageBox.warning(main, L("打开账本失败", "Failed to open ledger"), str(e))
