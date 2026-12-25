"""在线率模块（v124）
—— 从 Pi 官方接口取「节点在线率（最近 90 天）」，与 Pi Desktop「问题排查」页同一数据源：
       GET https://sync.minepi.com/v1/node-selection-stats?uuid=<本机 Pi Desktop UUID>
   返回 stats = {user_start_date, availability, date_added}：
       availability   0~1 的在线率（官方固定按最近 90 天统计）
       date_added     数据更新到哪一天（最近活跃日）
       user_start_date 节点安装/启用日期

   本模块额外做两件事：
   1) 把每次刷新的结果写进 uptime_history.json，形成自己的长期曲线；
   2) 按在线率给出等级与整改建议（睡眠/断网/Docker 退出是最常见掉线原因）。
"""

import csv
import datetime as _dt
import json
import os
import re
import sys
import time
import urllib.request

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

import i18n


def L(zh, en):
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
C_RED = "#ff6b6b"

API = "https://sync.minepi.com/v1/node-selection-stats"
WINDOW_DAYS = 90
HIST_NAME = "uptime_history.json"


# ---------------- 路径 / 配置 ----------------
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


def _settings_path():
    for d in _dirs():
        p = os.path.join(d, "settings.json")
        if os.path.exists(p):
            return p
    return os.path.join(_dirs()[0], "settings.json")


def load_settings():
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def save_settings(patch):
    p = _settings_path()
    try:
        data = load_settings()
        data.update(patch or {})
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def hist_path():
    return os.path.join(_dirs()[0], HIST_NAME)


def load_hist():
    try:
        with open(hist_path(), encoding="utf-8") as f:
            rows = json.load(f)
            return rows if isinstance(rows, list) else []
    except Exception:  # noqa: BLE001
        return []


def save_hist(rows):
    try:
        with open(hist_path(), "w", encoding="utf-8") as f:
            json.dump(rows[-400:], f, ensure_ascii=False, indent=1)
        return True
    except Exception:  # noqa: BLE001
        return False


_UUID_RE = re.compile(r"UUID:\s*([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
                      r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")


def _uuid_from_logs(base, tail_bytes=400000):
    """V1.66.28：从 Pi Desktop 日志里捞 UUID（日志每小时会打一行 "UUID: xxxx"）。

    Pi Desktop 0.6.4 的 user-preferences 是 Electron safeStorage 加密的二进制，
    直接读 JSON 拿不到 uuid；日志里的明文 UUID 才是最稳的来源。
    """
    for name in ("main.log", "main.old.log"):
        p = os.path.join(base, "logs", name)
        try:
            with open(p, "rb") as f:
                try:
                    f.seek(-tail_bytes, os.SEEK_END)
                except Exception:  # noqa: BLE001
                    f.seek(0)
                txt = f.read().decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001
            continue
        ms = _UUID_RE.findall(txt)
        if ms:
            return ms[-1]
    return ""


def pi_desktop_uuid():
    """Pi Desktop 的机器 UUID——官方接口就用它认节点。

    顺序：user-preferences.json（旧版明文）→ Pi Desktop 日志（0.6.x 加密后走这里）
    → 手工填在设置里的 up_uuid。拿到后顺手缓存进设置，下次不必再扫日志。
    """
    cands = []
    appdata = os.environ.get("APPDATA") or ""
    if appdata:
        cands.append(os.path.join(appdata, "Pi Network", "user-preferences.json"))
    cands.append(os.path.join(os.path.expanduser("~"), "AppData", "Roaming",
                              "Pi Network", "user-preferences.json"))
    for p in cands:
        try:
            with open(p, encoding="utf-8") as f:
                j = json.load(f)
            u = (j.get("uuid") or "").strip()
            if u:
                return u
        except Exception:  # noqa: BLE001
            continue
    base = os.path.join(appdata, "Pi Network") if appdata else ""
    if base:
        u = _uuid_from_logs(base)
        if u:
            try:
                save_settings({"up_uuid": u})
            except Exception:  # noqa: BLE001
                pass
            return u
    return ""


def node_uuid():
    """优先 Pi Desktop 现成的 UUID（含日志），其次用设置里手填的。"""
    return pi_desktop_uuid() or str(load_settings().get("up_uuid") or "").strip()


# ---------------- 数据 ----------------
def fetch_stats(uuid, timeout=20):
    """返回 (stats dict, err str)。stats: availability/date_added/user_start_date"""
    uuid = (uuid or "").strip()
    if not uuid:
        return None, L("没找到本机 Pi Desktop 的 UUID，请先在设置里手填。",
                       "Pi Desktop UUID not found. Fill it in settings.")
    url = "%s?uuid=%s" % (API, uuid)
    req = urllib.request.Request(url, headers={
        "User-Agent": "PiNodeGuardian/%s" % "v124",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8", "ignore"))
    except Exception as e:  # noqa: BLE001
        return None, L("请求失败：%s" % e, "Request failed: %s" % e)
    st = (body or {}).get("stats") or {}
    if not st:
        return None, L("接口没返回数据（节点可能还没被统计过）。",
                       "No stats returned (node may not be counted yet).")
    return st, ""


def window_of(start_date, last_date, days=WINDOW_DAYS):
    """官方口径：从「最近活跃日往前 90 天」和「节点启用日」里取较晚的那个。"""
    try:
        last = _dt.date.fromisoformat((last_date or "")[:10])
    except Exception:  # noqa: BLE001
        return "", ""
    lo = last - _dt.timedelta(days=days)
    try:
        start = _dt.date.fromisoformat((start_date or "")[:10])
        if start < lo:
            start = lo
    except Exception:  # noqa: BLE001
        start = lo
    return start.isoformat(), last.isoformat()


def level_of(pct):
    """返回 (等级中文, 等级英文, 颜色, 建议中文, 建议英文)"""
    if pct is None:
        return ("暂无数据", "No data", C_DIM, "", "")
    if pct >= 95:
        return (L("优秀", "Excellent"), "Excellent", C_GREEN,
                L("基本不掉线，保持现在的开机与常驻设置即可。",
                  "Solid uptime. Keep the current power settings."), "")
    if pct >= 85:
        return (L("良好", "Good"), "Good", C_GREEN,
                L("偶有短暂掉线：检查是否每天有重启、系统更新后没自动拉起 Docker。",
                  "Occasional gaps: check for daily reboots or Docker not restarting."), "")
    if pct >= 70:
        return (L("一般", "Fair"), L("Fair", "Fair"), C_GOLD,
                L("掉线偏多：关掉睡眠/休眠，Docker Desktop 设为开机自启，别随手关窗口。",
                  "Too many gaps: disable sleep/hibernate, enable Docker at startup."), "")
    return (L("偏低", "Low"), "Low", C_RED,
            L("掉线严重：多数是长时间关机、睡眠或网络中断。建议 24 小时开机 + 有线网络 + 定时任务保活。",
              "Low uptime: long shutdowns/sleeps. Keep the machine on 24/7 on wired network."), "")


def record_point(stats, pct, w_start, w_end):
    """把一次查询写进历史（同一天只留最新一条）。"""
    rows = load_hist()
    today = _dt.date.today().isoformat()
    row = {
        "t": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "d": today,
        "pct": round(pct, 2) if pct is not None else None,
        "w0": w_start,
        "w1": w_end,
        "start": (stats.get("user_start_date") or "")[:10],
        "last": (stats.get("date_added") or "")[:10],
    }
    rows = [r for r in rows if r.get("d") != today]
    rows.append(row)
    rows.sort(key=lambda r: r.get("d") or "")
    save_hist(rows)
    return rows


# ---------------- 曲线 ----------------
class UpChart(QWidget):
    """在线率历史曲线（本地每次刷新留点）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.setMinimumHeight(190)

    def set_rows(self, rows):
        self.rows = rows or []
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(8, 10, self.width() - 20, self.height() - 40)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(24, 15, 46, 160))
        p.drawRoundedRect(r, 12, 12)

        rows = [x for x in self.rows if x.get("pct") is not None]
        p.setPen(QColor(C_DIM))
        f = QFont()
        f.setPointSize(8)
        p.setFont(f)
        if len(rows) < 2:
            p.drawText(r, Qt.AlignCenter,
                       L("历史点还不够（每刷新一次记一个点，2 天后成线）",
                         "Not enough points yet (one per refresh)"))
            p.end()
            return

        # 网格 + 纵向刻度 0/50/100
        for i, v in enumerate((100, 75, 50, 25, 0)):
            y = r.top() + r.height() * i / 4.0
            p.setPen(QPen(QColor(C_LINE), 1))
            p.drawLine(QPointF(r.left() + 30, y), QPointF(r.right(), y))
            p.setPen(QColor(C_DIM))
            p.drawText(QRectF(r.left(), y - 9, 28, 18), Qt.AlignRight | Qt.AlignVCenter, str(v))

        x0 = r.left() + 34
        w = r.right() - x0
        n = len(rows)
        pts = []
        for i, row in enumerate(rows):
            x = x0 + (w * i / max(1, n - 1))
            y = r.top() + r.height() * (1 - min(100.0, max(0.0, row["pct"])) / 100.0)
            pts.append(QPointF(x, y))

        grad = QLinearGradient(0, r.top(), 0, r.bottom())
        grad.setColorAt(0.0, QColor(139, 107, 255, 120))
        grad.setColorAt(1.0, QColor(139, 107, 255, 0))
        path_pen = QPen(QColor(C_PURPLE), 2)
        p.setPen(path_pen)
        for i in range(1, len(pts)):
            p.drawLine(pts[i - 1], pts[i])
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(C_GOLD)))
        for pt in pts[-1:]:
            p.drawEllipse(pt, 3.5, 3.5)

        p.setPen(QColor(C_DIM))
        p.drawText(QRectF(x0, r.bottom() + 4, w, 18), Qt.AlignLeft, rows[0].get("d") or "")
        p.drawText(QRectF(x0, r.bottom() + 4, w, 18), Qt.AlignRight, rows[-1].get("d") or "")
        p.end()


class _Worker(QThread):
    done = Signal(object, str)

    def __init__(self, uuid):
        super().__init__()
        self.uuid = uuid

    def run(self):
        try:
            st, err = fetch_stats(self.uuid)
        except Exception as e:  # noqa: BLE001
            st, err = None, str(e)
        self.done.emit(st or {}, err)


# ---------------- 面板 ----------------
class UptimePane(QWidget):
    want_size = (980, 720)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.stats = {}
        self.rows = load_hist()
        self._worker = None
        self._ts = 0.0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self.lbl_meta = QLabel("")
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_meta)

        # 大数字卡
        card = QFrame()
        card.setStyleSheet(
            "QFrame{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #221640,stop:1 #17102c);"
            "border:1px solid #3a2c63;border-radius:16px;}")
        cl = QHBoxLayout(card)
        cl.setContentsMargins(22, 18, 22, 18)
        cl.setSpacing(18)

        self.lbl_pct = QLabel("--")
        self.lbl_pct.setStyleSheet("font-size:52px;font-weight:800;color:%s;border:none;" % C_GREEN)
        cl.addWidget(self.lbl_pct)

        mid = QVBoxLayout()
        mid.setSpacing(4)
        self.lbl_level = QLabel("--")
        self.lbl_level.setStyleSheet("font-size:16px;font-weight:700;color:%s;border:none;" % C_GOLD)
        self.lbl_win = QLabel("")
        self.lbl_win.setStyleSheet("font-size:13px;color:%s;border:none;" % C_TEXT)
        self.lbl_win.setWordWrap(True)
        mid.addWidget(self.lbl_level)
        mid.addWidget(self.lbl_win)
        cl.addLayout(mid, 1)

        right = QVBoxLayout()
        right.setSpacing(4)
        self.lbl_start = QLabel("")
        self.lbl_start.setStyleSheet("font-size:12px;color:%s;border:none;" % C_DIM)
        self.lbl_last = QLabel("")
        self.lbl_last.setStyleSheet("font-size:12px;color:%s;border:none;" % C_DIM)
        right.addWidget(self.lbl_start)
        right.addWidget(self.lbl_last)
        cl.addLayout(right)
        lay.addWidget(card)

        # 建议
        self.lbl_tip = QLabel("")
        self.lbl_tip.setWordWrap(True)
        self.lbl_tip.setStyleSheet(
            "font-size:12.5px;color:#d6cdf1;background:rgba(110,84,180,0.14);"
            "border:1px solid #3a2c63;border-radius:10px;padding:8px 12px;")
        lay.addWidget(self.lbl_tip)

        # 工具条
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.b_refresh = QPushButton(L("刷新", "Refresh"))
        self.b_copy = QPushButton(L("复制结论", "Copy"))
        self.b_exp = QPushButton(L("导出历史 CSV", "Export CSV"))
        for b, tip in ((self.b_refresh, L("重新向 Pi 官方接口取一次在线率", "Fetch uptime again")),
                       (self.b_copy, L("复制一行结论，方便发群/贴文档", "Copy a one-line summary")),
                       (self.b_exp, L("把本机记录过的在线率历史导出", "Export local history"))):
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2b1c4e,stop:1 #3a2266);"
                "color:#dcd2ff;border:1px solid #6b52b8;border-radius:9px;font-size:12.5px;"
                "font-weight:700;padding:0 14px;}"
                "QPushButton:hover{background:#4b2f86;border-color:#a98bff;color:#fff;}")
        bar.addWidget(self.b_refresh)
        bar.addWidget(self.b_copy)
        bar.addWidget(self.b_exp)
        bar.addStretch(1)
        self.lbl_state = QLabel(L("就绪", "Ready"))
        self.lbl_state.setStyleSheet("font-size:12px;color:%s;" % C_DIM)
        bar.addWidget(self.lbl_state)
        lay.addLayout(bar)

        self.b_refresh.clicked.connect(self.fetch)
        self.b_copy.clicked.connect(self.copy_summary)
        self.b_exp.clicked.connect(self.export_csv)

        # 曲线
        self.chart = UpChart()
        lay.addWidget(self.chart, 3)

        # 历史表
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels([
            L("记录时间", "Checked"), L("在线率", "Uptime"),
            L("统计区间起", "From"), L("统计区间止", "To")])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setStyleSheet(
            "QTableWidget{background:transparent;border:1px solid %s;border-radius:10px;"
            "color:%s;gridline-color:#2a1f4a;font-size:12.5px;}"
            "QHeaderView::section{background:#201541;color:%s;border:none;padding:6px;"
            "font-size:12px;}" % (C_LINE, C_TEXT, C_DIM))
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Stretch)
        lay.addWidget(self.tbl, 3)

        self.refresh_view()

    # -------- DetailWindow 入口 --------
    def refresh(self, d=None):
        if self._worker is not None:
            return
        # 超过 6 小时（或第一次打开）自动重取；否则直接用缓存渲染
        if not self.stats or (time.time() - self._ts) > 6 * 3600:
            self.fetch()
        else:
            self.refresh_view()

    # -------- 取数 --------
    def fetch(self):
        if self._worker is not None:
            return
        uuid = node_uuid()
        if not uuid:
            self.lbl_state.setText(L("找不到 UUID", "UUID missing"))
            self.lbl_tip.setText(L(
                "没有读到 Pi Desktop 的 UUID。请确认本机装了 Pi Desktop（Pi Network 桌面版）并至少登录过一次；"
                "或在本程序 settings.json 里加一项 \"up_uuid\": \"你的UUID\"。",
                "Pi Desktop UUID not found. Install/sign in to Pi Desktop, or add \"up_uuid\" in settings.json."))
            return
        self.lbl_state.setText(L("正在向 Pi 官方接口取数…", "Fetching…"))
        self._worker = _Worker(uuid)
        self._worker.done.connect(self._on_stats)
        self._worker.start()

    def _on_stats(self, st, err):
        self._worker = None
        if err or not st:
            self.lbl_state.setText(L("取数失败", "Failed"))
            self.lbl_tip.setText(err or L("接口没有返回数据。", "No data returned."))
            return
        self.stats = st
        self._ts = time.time()
        avail = st.get("availability")
        pct = None if avail is None else float(avail) * 100.0
        w0, w1 = window_of(st.get("user_start_date"), st.get("date_added"))
        if pct is not None:
            self.rows = record_point(st, pct, w0, w1)
        self.lbl_state.setText(L("更新于 %s" % _dt.datetime.now().strftime("%H:%M"),
                                 "Updated %s" % _dt.datetime.now().strftime("%H:%M")))
        self.refresh_view()

    # -------- 渲染 --------
    def refresh_view(self):
        st = self.stats or {}
        avail = st.get("availability")
        pct = None if avail is None else float(avail) * 100.0
        w0, w1 = window_of(st.get("user_start_date"), st.get("date_added"))
        lv, _lven, color, tip, _t2 = level_of(pct)

        if pct is None:
            self.lbl_pct.setText("--")
            self.lbl_level.setText(L("还没有数据", "No data"))
            self.lbl_win.setText(L("点上方「刷新」取一次在线率", "Press Refresh"))
        else:
            self.lbl_pct.setText("%.2f%%" % pct)
            self.lbl_pct.setStyleSheet(
                "font-size:52px;font-weight:800;color:%s;border:none;" % color)
            self.lbl_level.setText(L("等级：%s" % lv, "Level: %s" % _lven))
            self.lbl_level.setStyleSheet(
                "font-size:16px;font-weight:700;color:%s;border:none;" % color)
            self.lbl_win.setText(L("统计区间：%s 至 %s（官方 90 天口径）" % (w0, w1),
                                   "Window: %s → %s (official 90-day)" % (w0, w1)))
        self.lbl_tip.setText(tip if tip else L(
            "在线率＝官方按最近 90 天统计的节点在线时长占比，和 Pi Desktop「问题排查」页同一个数。",
            "Uptime = share of time your node was online over the last 90 days (official)."))

        self.lbl_start.setText(L("节点启用日期：%s" % ((st.get("user_start_date") or "--")[:10]),
                                 "Node start: %s" % ((st.get("user_start_date") or "--")[:10])))
        self.lbl_last.setText(L("数据更新至：%s" % ((st.get("date_added") or "--")[:10]),
                                "Data as of: %s" % ((st.get("date_added") or "--")[:10])))

        self.lbl_meta.setText(L(
            "数据源：Pi 官方 sync.minepi.com（与 Pi Desktop 同源）　｜　"
            "本机 UUID：%s　｜　本地历史 %d 个点",
            "Source: sync.minepi.com (same as Pi Desktop)　｜　UUID: %s　｜　%d local points") % (
                node_uuid() or "--", len(self.rows)))

        self.chart.set_rows(self.rows)
        self.tbl.setRowCount(0)
        for row in reversed(self.rows[-120:]):
            r = self.tbl.rowCount()
            self.tbl.insertRow(r)
            vals = [row.get("t") or "--",
                    ("%.2f%%" % row["pct"]) if row.get("pct") is not None else "--",
                    row.get("w0") or "--", row.get("w1") or "--"]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                it.setTextAlignment(Qt.AlignCenter)
                self.tbl.setItem(r, c, it)

    # -------- 动作 --------
    def copy_summary(self):
        st = self.stats or {}
        avail = st.get("availability")
        pct = None if avail is None else float(avail) * 100.0
        w0, w1 = window_of(st.get("user_start_date"), st.get("date_added"))
        lv, _e, _c, tip, _t = level_of(pct)
        txt = L("节点在线率（最近 90 天）：%s，统计区间 %s 至 %s，等级：%s。%s",
                "Node uptime (last 90d): %s, window %s → %s, level: %s. %s") % (
            ("%.2f%%" % pct) if pct is not None else "--", w0 or "--", w1 or "--", lv, tip)
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(txt)
            self.lbl_state.setText(L("已复制", "Copied"))
        except Exception:  # noqa: BLE001
            pass

    def export_csv(self):
        if not self.rows:
            QMessageBox.information(self, L("没有历史", "No history"),
                                    L("先点一次「刷新」攒一个点再导出。", "Refresh once first."))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, L("导出在线率历史", "Export uptime history"),
            os.path.join(os.path.expanduser("~"), "Desktop",
                         "节点在线率历史_%s.csv" % _dt.date.today().isoformat()),
            "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["记录时间", "日期", "在线率%", "统计区间起", "统计区间止", "节点启用", "数据截至"])
                for r in self.rows:
                    w.writerow([r.get("t"), r.get("d"), r.get("pct"), r.get("w0"),
                                r.get("w1"), r.get("start"), r.get("last")])
            self.lbl_state.setText(L("已导出", "Exported"))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, L("导出失败", "Export failed"), str(e))


def build_pane_class():
    return UptimePane


# ---------------- 每日自动留点 ----------------
_SNAP = []


def snapshot_async():
    """程序在跑的时候，每天自动取一次在线率并记进历史（不弹窗、不阻塞界面）。"""
    try:
        rows = load_hist()
        today = _dt.date.today().isoformat()
        if any(r.get("d") == today for r in rows):
            return False
        uuid = node_uuid()
        if not uuid:
            return False
        w = _Worker(uuid)

        def _fin(st, err):
            try:
                if st and st.get("availability") is not None:
                    pct = float(st["availability"]) * 100.0
                    w0, w1 = window_of(st.get("user_start_date"), st.get("date_added"))
                    record_point(st, pct, w0, w1)
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    _SNAP.remove(w)
                except Exception:  # noqa: BLE001
                    pass

        w.done.connect(_fin)
        _SNAP.append(w)
        w.start()
        return True
    except Exception:  # noqa: BLE001
        return False
