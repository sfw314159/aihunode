"""生态商家模块（v109）
—— Pi 生态商家概览（官方公布口径）+ 本地商家名录检索（可导入 CSV）。

数据来源说明：
1. 概览数字来自 Pi 官方公开口径（Pi Ecosystem Summit 2026-11-17 / Map of Pi 官方公布），
   只做展示，不联网抓取；
2. 商家明细：Pi 官方 socialchain 接口需要 App Key，Map of Pi 没有公开名录接口，
   所以本模块的"商家检索"读本地 eco_shops.json（内置示例数据），
   你可以用"导入 CSV"把自己的名录导进来，程序负责搜索、排序、统计。
"""

import csv
import json
import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

import i18n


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

DATA_NAME = "eco_shops.json"
# 官方生态专区：子域 ecosystem + 主域 pinet.com，Pi Core Team 运营
OFFICIAL_URL = "https://ecosystem.pinet.com"

# 官方口径（2026-11-17 Pi Ecosystem Summit / Map of Pi 公布）
NOTE_EN = {
    "shops": "Listed on Map of Pi",
    "active": "Traded in the last 30 days",
    "apps": "Mainnet integration completed",
    "nodes": "Official node count",
    "kyc": "Pioneers who passed real-name check",
    "stake": "Locked to support the ecosystem",
}

OFFICIAL = [
    ("shops", "生态商家", "Ecosystem merchants", "148,000+", "Map of Pi 收录商家"),
    ("active", "活跃商家", "Active merchants", "49,000", "近 30 天有成交"),
    ("apps", "主网应用", "Mainnet apps", "300+", "已完成主网集成"),
    ("nodes", "活跃节点", "Active nodes", "421,000", "官方节点口径"),
    ("kyc", "完成 KYC", "KYC passed", "18,100,000", "先行者实名通过"),
    ("stake", "生态质押", "Ecosystem staked", "111,000,000 Pi", "锁仓支持生态"),
]

COLS = [
    ("name", "商家名称", 215, "Name"),
    ("cat", "类别", 100, "Category"),
    ("region", "地区", 165, "Region"),
    ("score", "评分", 68, "Rating"),
    ("heat", "热度", 80, "Heat"),
    ("state", "活跃", 70, "Active"),
    ("url", "链接", 190, "Link"),
]

SAMPLE = [
    {"name": "示例 · Pi 咖啡工坊", "cat": "餐饮", "region": "中国 / 重庆", "score": 4.8,
     "heat": 9820, "state": "活跃", "url": "https://ecosystem.pinet.com", "sample": True},
    {"name": "示例 · Pi 数码配件店", "cat": "数码", "region": "中国 / 深圳", "score": 4.6,
     "heat": 7410, "state": "活跃", "url": "https://ecosystem.pinet.com", "sample": True},
    {"name": "示例 · Pi 旅行民宿", "cat": "住宿", "region": "越南 / 岘港", "score": 4.7,
     "heat": 6035, "state": "活跃", "url": "https://ecosystem.pinet.com", "sample": True},
    {"name": "示例 · Pi 手作家居", "cat": "家居", "region": "尼日利亚 / 拉各斯", "score": 4.4,
     "heat": 4120, "state": "活跃", "url": "https://ecosystem.pinet.com", "sample": True},
    {"name": "示例 · Pi 生鲜市集", "cat": "食品", "region": "韩国 / 首尔", "score": 4.5,
     "heat": 3980, "state": "活跃", "url": "https://ecosystem.pinet.com", "sample": True},
    {"name": "示例 · Pi 汽车服务", "cat": "服务", "region": "巴西 / 圣保罗", "score": 4.2,
     "heat": 2600, "state": "暂停", "url": "https://ecosystem.pinet.com", "sample": True},
]


SAMPLE_ROW_EN = {
    "示例 · Pi 咖啡工坊": "Sample · Pi Coffee Workshop",
    "示例 · Pi 数码配件店": "Sample · Pi Digital Accessories",
    "示例 · Pi 旅行民宿": "Sample · Pi Travel Homestay",
    "示例 · Pi 手作家居": "Sample · Pi Handmade Home",
    "示例 · Pi 生鲜市集": "Sample · Pi Fresh Market",
    "示例 · Pi 汽车服务": "Sample · Pi Auto Service",
    "餐饮": "Dining", "数码": "Digital", "住宿": "Stay",
    "家居": "Home", "食品": "Food", "服务": "Service",
    "中国 / 重庆": "China / Chongqing", "中国 / 深圳": "China / Shenzhen",
    "越南 / 岘港": "Vietnam / Da Nang", "尼日利亚 / 拉各斯": "Nigeria / Lagos",
    "韩国 / 首尔": "South Korea / Seoul", "巴西 / 圣保罗": "Brazil / Sao Paulo",
}


def _rv(v):
    """示例行字段单语化：EN 模式下把内置示例的中文名/类别/地区换英文。"""
    s = str(v or "")
    try:
        if i18n.is_en():
            return SAMPLE_ROW_EN.get(s, s)
    except Exception:  # noqa: BLE001
        pass
    return s


def _dirs():
    ds = []
    try:
        if getattr(sys, "frozen", False):
            ds.append(os.path.dirname(sys.executable))
            ds.append(getattr(sys, "_MEIPASS", "") or "")
    except Exception:  # noqa: BLE001
        pass
    try:
        ds.append(os.path.dirname(os.path.abspath(__file__)))
    except Exception:  # noqa: BLE001
        pass
    ds.append(os.getcwd())
    out = []
    for d in ds:
        if d and d not in out and os.path.isdir(d):
            out.append(d)
    return out


def data_path():
    """优先读写 exe 同目录（用户可编辑），找不到再退回打包目录。"""
    for d in _dirs():
        p = os.path.join(d, DATA_NAME)
        if os.path.exists(p):
            return p
    ds = _dirs()
    return os.path.join(ds[0] if ds else ".", DATA_NAME)


def load():
    p = data_path()
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        shops = d.get("shops") if isinstance(d, dict) else d
        if isinstance(shops, list):
            return {"meta": (d.get("meta") if isinstance(d, dict) else {}) or {},
                    "shops": shops, "path": p}
    except Exception:  # noqa: BLE001
        pass
    return {"meta": {"sample": True}, "shops": list(SAMPLE), "path": p}


def save(d, path=None):
    p = path or data_path()
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    return p


def plant(rows, name="", region=""):
    """把一行 CSV 字典补成标准结构；字段名宽容匹配。"""
    def pick(*keys):
        for k in keys:
            for kk in row_keys:
                if kk.lower().replace(" ", "") == k.lower().replace(" ", ""):
                    return rows[kk]
        return ""

    row_keys = list(rows.keys())
    out = {
        "name": pick("名称", "商家名称", "商家", "name", "shop"),
        "cat": pick("类别", "分类", "行业", "category", "type"),
        "region": pick("地区", "城市", "国家", "region", "city", "country"),
        "score": pick("评分", "分数", "score", "rating"),
        "heat": pick("热度", "人气", "单量", "heat", "orders"),
        "state": pick("状态", "活跃", "state", "status") or "活跃",
        "url": pick("链接", "网址", "url", "link"),
    }
    try:
        out["score"] = float(out["score"])
    except Exception:  # noqa: BLE001
        out["score"] = 0.0
    try:
        out["heat"] = int(float(out["heat"]))
    except Exception:  # noqa: BLE001
        out["heat"] = 0
    out["state"] = str(out["state"])
    for k in ("name", "cat", "region", "url"):
        out[k] = str(out[k]).strip()
    if not out["name"]:
        return None
    return out


def read_csv(path):
    rows = []
    for enc in ("utf-8-sig", "gbk", "utf-8"):
        try:
            with open(path, encoding=enc, newline="") as f:
                for r in csv.DictReader(f):
                    o = plant(r)
                    if o:
                        rows.append(o)
            return rows
        except UnicodeDecodeError:
            rows = []
            continue
        except Exception:  # noqa: BLE001
            return rows
    return rows


class EcoPane(QWidget):
    def __init__(self, main=None, parent=None):
        super().__init__(parent)
        self.main = main
        self.data = load()
        self.sort_key = "heat"
        self.build()

    # ---------- UI ----------
    def build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(9)

        head = QHBoxLayout()
        t = QLabel(L("生态商家", "Ecosystem Merchants"))
        t.setStyleSheet("font-size:17px;font-weight:800;color:%s;" % C_TEXT)
        head.addWidget(t)
        head.addStretch(1)
        self.lbl_scope = QLabel(L("官方口径 · 2026-11 Pi 生态峰会",
                                  "Official · Pi Ecosystem Summit 2026-11"))
        self.lbl_scope.setStyleSheet("font-size:11.5px;color:%s;" % C_DIM)
        head.addWidget(self.lbl_scope)
        b_off = QPushButton(L("打开官方生态 \u2197", "Official ecosystem \u2197"))
        b_off.setFixedHeight(30)
        b_off.setCursor(Qt.PointingHandCursor)
        b_off.setToolTip(OFFICIAL_URL)
        b_off.setStyleSheet(
            "QPushButton{background:rgba(90,200,250,0.14);color:%s;border:1px solid #2f6f8f;"
            "border-radius:9px;font-size:12.5px;font-weight:700;padding:0 12px;}"
            "QPushButton:hover{background:rgba(90,200,250,0.28);color:#fff;}" % C_BLUE)
        b_off.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(OFFICIAL_URL)))
        head.addWidget(b_off)
        lay.addLayout(head)

        # 概览卡
        grid = QGridLayout()
        grid.setSpacing(8)
        self.tiles = {}
        for i, (key, zh, en, num, note) in enumerate(OFFICIAL):
            card = QFrame()
            card.setStyleSheet("QFrame{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
                               "stop:0 rgba(60,38,105,0.55),stop:1 rgba(30,20,58,0.55));"
                               "border:1px solid %s;border-radius:11px;}" % C_LINE)
            v = QVBoxLayout(card)
            v.setContentsMargins(11, 8, 11, 8)
            v.setSpacing(2)
            lab = QLabel(L(zh, en))
            lab.setStyleSheet("font-size:11.5px;color:%s;border:0;" % C_DIM)
            val = QLabel(num)
            val.setStyleSheet("font-size:19px;font-weight:800;color:%s;border:0;" % C_GOLD)
            nt = QLabel(L(note, NOTE_EN.get(key, note)))
            nt.setStyleSheet("font-size:10.5px;color:#6f6688;border:0;")
            v.addWidget(lab)
            v.addWidget(val)
            v.addWidget(nt)
            grid.addWidget(card, i // 3, i % 3)
            self.tiles[key] = val
        lay.addLayout(grid)

        # 工具栏
        bar = QHBoxLayout()
        bar.setSpacing(7)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(L("输入商家名称 / 类别 / 地区，回车检索",
                                       "Search name / category / region, press Enter"))
        self.edit.setFixedHeight(32)
        self.edit.setStyleSheet(
            "QLineEdit{background:#160f2b;border:1px solid %s;border-radius:9px;"
            "color:%s;font-size:13px;padding:0 10px;}"
            "QLineEdit:focus{border-color:%s;}" % (C_LINE, C_TEXT, C_PURPLE))
        self.edit.textChanged.connect(self.refresh)
        bar.addWidget(self.edit, 3)

        self.btns = {}
        for key, zh, en in (("heat", "按热度", "By heat"), ("score", "按评分", "By rating"),
                            ("name", "按名称", "By name")):
            b = QPushButton(L(zh, en))
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:rgba(110,84,180,0.16);color:#cfc6ec;border:1px solid %s;"
                "border-radius:9px;font-size:12.5px;padding:0 11px;}"
                "QPushButton:checked{background:rgba(139,107,255,0.45);color:#fff;"
                "border-color:%s;}" % (C_LINE, C_PURPLE))
            b.clicked.connect(lambda _=False, k=key: self.set_sort(k))
            self.btns[key] = b
            bar.addWidget(b)
        self.btns["heat"].setChecked(True)

        b_imp = QPushButton(L("导入 CSV", "Import CSV"))
        b_imp.setFixedHeight(32)
        b_imp.setCursor(Qt.PointingHandCursor)
        b_imp.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
            "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:12.5px;"
            "font-weight:700;padding:0 11px;}"
            "QPushButton:hover{background:#5b3aa8;color:#fff;}")
        b_imp.clicked.connect(self.import_csv)
        bar.addWidget(b_imp)

        b_tpl = QPushButton(L("模板", "Template"))
        b_tpl.setFixedHeight(32)
        b_tpl.setCursor(Qt.PointingHandCursor)
        b_tpl.setStyleSheet(
            "QPushButton{background:rgba(110,84,180,0.16);color:#cfc6ec;border:1px solid %s;"
            "border-radius:9px;font-size:12.5px;padding:0 11px;}"
            "QPushButton:hover{color:#fff;border-color:%s;}" % (C_LINE, C_PURPLE))
        b_tpl.clicked.connect(self.export_template)
        bar.addWidget(b_tpl)
        lay.addLayout(bar)

        self.tb = QTableWidget(0, len(COLS))
        self.tb.setHorizontalHeaderLabels([L(c[1], c[3]) for c in COLS])
        self.tb.verticalHeader().setVisible(False)
        self.tb.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tb.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tb.setAlternatingRowColors(True)
        self.tb.setStyleSheet(
            "QTableWidget{background:#140e28;border:1px solid %s;border-radius:10px;"
            "color:%s;font-size:12.5px;alternate-background-color:#1a1233;}"
            "QHeaderView::section{background:#221741;color:#b6a9d8;border:0;padding:6px 4px;"
            "font-size:12px;font-weight:700;}"
            "QHeaderView{background:#140e28;}"
            "QTableWidget QTableCornerButton::section{background:#140e28;border:0;}"
            "QTableWidget::viewport{background:#140e28;}"
            "QTableWidget::item:selected{background:rgba(139,107,255,0.42);}" % (C_LINE, C_TEXT))
        for i, c in enumerate(COLS):
            self.tb.setColumnWidth(i, c[2])
        self.tb.horizontalHeader().setStretchLastSection(True)   # 右侧不留白块
        self.tb.setWordWrap(False)
        lay.addWidget(self.tb, 1)

        self.lbl_hint = QLabel(L(
            "说明：官方生态专区是 %s（Pi Core Team 运营），页面内的 Apps 列表不是公开 JSON 接口，"
            "程序只做入口、不抓页面。商家名录用本地表：内置为示例，可用「导入 CSV」换成你自己的商家表"
            "（列名：名称/类别/地区/评分/热度/状态/链接）。据官方口径，商家明细接口需要 App Key。" % OFFICIAL_URL,
            "Note: the official ecosystem hub is %s (run by Pi Core Team); its app list is not a public "
            "JSON API, so this program only links to it and never scrapes it. The merchant directory is "
            "local: built-in rows are samples — use Import CSV for your own list. "
            "Pi's merchant API needs an App Key." % OFFICIAL_URL))
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setStyleSheet("font-size:11.5px;color:%s;" % C_DIM)
        lay.addWidget(self.lbl_hint)

        self.refresh()

    # ---------- 数据操作 ----------
    def set_sort(self, key):
        self.sort_key = key
        for k, b in self.btns.items():
            b.setChecked(k == key)
        self.refresh()

    def rows_all(self):
        return self.data.get("shops") or []

    def filtered(self):
        q = (self.edit.text() or "").strip().lower()
        rows = self.rows_all()
        if q:
            rows = [r for r in rows
                    if q in str(r.get("name", "")).lower()
                    or q in str(r.get("cat", "")).lower()
                    or q in str(r.get("region", "")).lower()]
        if self.sort_key == "score":
            rows = sorted(rows, key=lambda r: (-float(r.get("score") or 0),
                                               -int(r.get("heat") or 0)))
        elif self.sort_key == "name":
            rows = sorted(rows, key=lambda r: str(r.get("name", "")))
        else:
            rows = sorted(rows, key=lambda r: -int(r.get("heat") or 0))
        return rows

    def refresh(self, *_):
        rows = self.filtered()
        total = len(self.rows_all())
        self.tb.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [_rv(r.get("name", "")), _rv(r.get("cat", "")), _rv(r.get("region", "")),
                    ("%.1f" % float(r.get("score") or 0)) if r.get("score") else "-",
                    "{:,}".format(int(r.get("heat") or 0)),
                    L("活跃", "Active") if str(r.get("state", "")).startswith(("活跃", "Active"))
                    else L("暂停", "Paused"),
                    str(r.get("url", ""))]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j in (3, 4, 5):
                    it.setTextAlignment(Qt.AlignCenter)
                self.tb.setItem(i, j, it)

        active = sum(1 for r in self.rows_all()
                     if str(r.get("state", "")).startswith(("活跃", "Active")))
        q = (self.edit.text() or "").strip()
        if q:
            self.lbl_hint.setText(L(
                "检索「%s」：命中 %d 家 / 名录共 %d 家（活跃 %d 家）。数据源：本地 eco_shops.json"
                % (q, len(rows), total, active),
                "Search \"%s\": %d of %d merchants (active %d). Source: local eco_shops.json"
                % (q, len(rows), total, active)))
        else:
            self.lbl_hint.setText(L(
                "名录共 %d 家，其中活跃 %d 家。数据源：本地 eco_shops.json；"
                "官方生态专区 %s 只做入口不抓取，商家明细接口需 App Key。"
                % (total, active, OFFICIAL_URL),
                "%d merchants, %d active. Source: local eco_shops.json; the official hub is linked, "
                "not scraped; the merchant API needs an App Key." % (total, active)))

    def import_csv(self):
        p, _ = QFileDialog.getOpenFileName(self, L("选择商家 CSV", "Choose merchant CSV"),
                                          "", "CSV (*.csv);;All files (*.*)")
        if not p:
            return
        rows = read_csv(p)
        if not rows:
            QMessageBox.warning(self, L("导入失败", "Import failed"),
                                L("这个 CSV 里没读到有效行，请确认表头包含「名称」。",
                                  "No valid rows found; make sure the header has a name column."))
            return
        d = {"meta": {"source": "csv", "file": os.path.basename(p),
                      "imported": __import__("time").strftime("%Y-%m-%d %H:%M")},
             "shops": rows}
        try:
            save(d)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, L("保存失败", "Save failed"), str(e))
        self.data = d
        self.refresh()
        QMessageBox.information(self, L("导入成功", "Imported"),
                                L("已导入 %d 家商家，写入 %s" % (len(rows), data_path()),
                                  "Imported %d merchants into %s" % (len(rows), data_path())))

    def export_template(self):
        p, _ = QFileDialog.getSaveFileName(self, L("保存模板", "Save template"),
                                           L("商家名录模板.csv", "merchant_template.csv"), "CSV (*.csv)")
        if not p:
            return
        try:
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow([L("名称", "Name"), L("类别", "Category"), L("地区", "Region"),
                            L("评分", "Rating"), L("热度", "Heat"), L("状态", "Active"),
                            L("链接", "Link")])
                for r in SAMPLE:
                    w.writerow([_rv(r["name"]), _rv(r["cat"]), _rv(r["region"]), r["score"],
                                r["heat"], r["state"], r["url"]])
            QMessageBox.information(self, L("已保存", "Saved"), p)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, L("保存失败", "Save failed"), str(e))
