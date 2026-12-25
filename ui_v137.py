# -*- coding: utf-8 -*-
"""v137 通用版面板：一键操作条 + 同类功能合并分组。

设计目标（用户要求）：
1. 换任何一台 Windows 电脑，双击就能用 —— 五个小白按钮走完全流程；
2. 原来散落的卡片按"同类"合并成四组：网络通道 / 区块同步 / 本机系统 / 资料与扩展。
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
    QDialog, QTextEdit, QFileDialog, QApplication,
)

try:
    import i18n
except Exception:  # noqa: BLE001
    i18n = None


def _is_en():
    try:
        return bool(i18n and i18n.is_en())
    except Exception:  # noqa: BLE001
        return False

ACCENT = "#2fa8ff"


def _qss_btn(bg1, bg2, border, fg="#ffffff"):
    # V1.66：字色＝底色（五行）所生之色，形成 水→木→火→土→金→水 的相生闭环
    return ("QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 %s,stop:1 %s);"
            "color:%s;border:1px solid %s;border-radius:12px;font-size:13.5px;font-weight:800;}"
            "QPushButton:hover{background:%s;}"
            "QPushButton:disabled{background:#2d2547;color:#6c6390;border:1px solid #3a2f5c;}" %
            (bg1, bg2, fg, border, bg1))


class ActionBar(QFrame):
    """一键操作条：五个按钮 = 通用版全部小白入口。"""

    # v147：按五行相生配色（用户指定口径）：蓝(水)→绿(木)→紫(火)→黄(土)→白/灰(金)
    # V1.66：顺序按用户口径改为 ①装环境 → ②配通道 → ③自检自修 → ④整改意见 → ⑤新手向导
    # （先把通道打通，自检时的"隧道握手/端口可达"才有意义）。颜色跟着位置走，相生链保持 水→木→火→土→金。
    STEPS = [
        ("env", "🧩 ① 装环境", "#1f5fd0", "#3aa0ff", "#8ecbff",
         "装环境：自动装/拉起 Docker，准备好镜像、容器和数据库盘（按本机路径自动生成）",
         "#8cf0b1"),
        ("tunnel", "🛡 ② 配通道", "#1f8f6a", "#34c98a", "#7ff0c6",
         "配通道：装 WireGuard、导入隧道配置、写 hosts、测通断（密钥当场输入，不落盘）",
         "#b26bff"),
        ("check", "🩺 ③ 自检自修", "#6a2fd0", "#a25cff", "#c9a6ff",
         "自检自修：Docker、容器、四服务、公网端口、落后块、隧道握手全查一遍，能修的当场修",
         "#ffe066"),
        ("report", "📋 ④ 整改意见", "#a8621f", "#ffb14d", "#ffd39a",
         "整改意见：把修不动的项列成清单，可一键复制或存成 txt，拿去给技术看",
         "#ececf3"),
        ("wizard", "🧭 ⑤ 新手向导", "#4a4a58", "#9a9aab", "#dcdce6",
         "新手向导：按 ① 装环境 → ② 配通道 → ③ 自检自修 → ④ 整改意见 走一遍完整流程",
         "#8ecdff"),
    ]

    # 英文界面用同一套按钮名和说明（一一对应，不换叫法）
    STEPS_EN = [
        ("env", "🧩 ① Setup", "Setup: auto-install/start Docker, prepare image, container and DB disk "
                              "(paths follow this PC automatically)"),
        ("tunnel", "🛡 ② Tunnel", "Tunnel: install WireGuard, import tunnel config, write hosts, test "
                                  "reachability (keys are entered on the spot, never saved)"),
        ("check", "🩺 ③ Self-check", "Self-check: check Docker, container, 4 services, public ports, "
                                     "blocks behind, tunnel handshake; fix what can be fixed"),
        ("report", "📋 ④ Fix list", "Fix list: items that could not be fixed are listed as a checklist, "
                                    "copy or save as txt and hand it to your technician"),
        ("wizard", "🧭 ⑤ Wizard", "Wizard: go through the whole flow — ① Setup → ② Tunnel → "
                                  "③ Self-check → ④ Fix list"),
    ]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("actbar")
        self.setStyleSheet(
            "#actbar{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            "stop:0 rgba(28,20,52,0.95),stop:1 rgba(18,13,34,0.95));"
            "border:1px solid #3b2c66;border-radius:16px;}")
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 5, 12, 5)
        v.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(9)
        bar = QFrame()
        bar.setFixedSize(3, 16)
        bar.setStyleSheet("background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #5ad1ff,stop:1 #b48cff);"
                          "border-radius:2px;")
        head.addWidget(bar)
        try:
            import i18n as _i18n
            _en = _i18n.is_en()
        except Exception:  # noqa: BLE001
            _en = False
        t = QLabel("Universal deployment · Beginner mode" if _en else "通用部署 · 小白操作")
        t.setStyleSheet("color:#efe9ff;font-size:14px;font-weight:800;letter-spacing:1.2px;")
        self._head_lbl = t
        head.addWidget(t)
        tag = QLabel("Tap these five on any PC" if _en else "换电脑也照着点这五个")
        tag.setStyleSheet("background:rgba(90,209,255,0.10);color:#7fd8f7;border:1px solid rgba(90,209,255,0.34);"
                          "border-radius:9px;padding:1px 8px;font-size:11.5px;font-weight:700;")
        self._head_tag = tag
        head.addWidget(tag)
        head.addStretch(1)
        v.addLayout(head)

        self.btns = {}
        self._labels = {}
        for base, en in zip(self.STEPS, self.STEPS_EN):
            key, text, c1, c2, bd, tip, fg = base
            self._labels[key] = (text, en[1])
            b = QPushButton(en[1] if _en else text)
            b.setFixedHeight(30)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(en[2] if _en else tip)
            b.setStyleSheet(_qss_btn(c1, c2, bd, fg))
            b.clicked.connect(lambda _=False, k=key: self._go(k))
            self.btns[key] = b
        # V1.66：窄窗改「两行：上三下二」，按钮不再并排五行，窗口才能压到 ~700px
        self._rows_host = QWidget()
        self._rows_v = QVBoxLayout(self._rows_host)
        self._rows_v.setContentsMargins(0, 0, 0, 0)
        self._rows_v.setSpacing(6)
        self._narrow_mode = None
        v.addWidget(self._rows_host)
        self.set_narrow(bool(getattr(win, "narrow", False)))

        self.lbl_hint = QLabel("Tap in order ①②③; after ③ finishes, tap ④ for the fix list."
                               if _en else "按 ①②③ 顺序点即可；③ 出结果后点 ④ 拿整改清单。")
        self.lbl_hint.setStyleSheet("color:#9b8fc4;font-size:11.5px;")
        self.lbl_hint.setVisible(False)  # V1.66.6: hint moved into tooltip, saves a row

    # ---- 语言切换：标题/标签/按钮/提示全部按当前语言重写（中文态绝不残留英文）----
    def retranslate(self):
        try:
            import i18n as _i18n
            _en = _i18n.is_en()
        except Exception:  # noqa: BLE001
            _en = False
        try:
            self._head_lbl.setText("Universal deployment · Beginner mode" if _en else "通用部署 · 小白操作")
            self._head_tag.setText("Tap these five on any PC" if _en else "换电脑也照着点这五个")
        except Exception:  # noqa: BLE001
            pass
        for base, en in zip(self.STEPS, self.STEPS_EN):
            b = self.btns.get(base[0])
            if b is None:
                continue
            try:
                b.setText(en[1] if _en else base[1])
                b.setToolTip(en[2] if _en else base[5])
            except Exception:  # noqa: BLE001
                pass
        try:
            self.lbl_hint.setText(
                "Tap in order ①②③; after ③ finishes, tap ④ for the fix list."
                if _en else "按 ①②③ 顺序点即可；③ 出结果后点 ④ 拿整改清单。")
        except Exception:  # noqa: BLE001
            pass
        self.fit_head()

    # ---- 语言切换后：按新文字重算标题/标签最小宽度，避免中英文长短差异被裁 ----
    def fit_head(self):
        try:
            for w in (getattr(self, "_head_lbl", None), getattr(self, "_head_tag", None)):
                if w is None:
                    continue
                fm = w.fontMetrics()
                w.setMinimumWidth(fm.horizontalAdvance(w.text()) + 6)
        except Exception:  # noqa: BLE001
            pass

    # ---- 排版：宽窗一行五个 / 窄窗两行（上三下二）----
    def set_narrow(self, flag):
        flag = bool(flag)
        if flag == self._narrow_mode:
            return
        self._narrow_mode = flag
        lay = self._rows_v
        while lay.count():
            it = lay.takeAt(0)
            sub = it.layout()
            if sub is not None:
                while sub.count():
                    sub.takeAt(0)
                sub.deleteLater()
        keys = [s[0] for s in self.STEPS]
        rows = (keys[:3], keys[3:]) if flag else (keys,)
        for ks in rows:
            row = QHBoxLayout()
            row.setSpacing(10)
            for k in ks:
                row.addWidget(self.btns[k])      # 同一批按钮，只用布局挪位置
            lay.addLayout(row)

    # ---- 动作分发 ----
    def _go(self, key):
        fn = getattr(self.win, "v137_action", None)
        if fn:
            fn(key)

    def set_busy(self, key, busy, text=None):
        b = self.btns.get(key)
        if not b:
            return
        b.setEnabled(not busy)
        if text:
            b.setText(text)

    def hint(self, txt):
        try:
            self.lbl_hint.setText(txt)
        except Exception:  # noqa: BLE001
            pass


class GroupHeader(QFrame):
    """分组标题条：把同类卡片并到一起。"""

    def __init__(self, icon, title, sub, color):
        super().__init__()
        self.setFixedHeight(38)
        self.setStyleSheet("background:rgba(255,255,255,0.03);border:1px solid %s;border-radius:12px;" % color)
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 4, 12, 4)
        h.setSpacing(9)
        i = QLabel(icon)
        i.setStyleSheet("color:%s;font-size:15px;font-weight:800;" % color)
        h.addWidget(i)
        try:
            import i18n as _i18n
            if _i18n.is_en():
                _e = _GRP_EN.get(title)
                if _e:
                    title, sub = _e
                else:
                    title = title or title
        except Exception:  # noqa: BLE001
            pass
        t = QLabel(title)
        t.setStyleSheet("color:#e8e2ff;font-size:14px;font-weight:800;letter-spacing:1px;")
        h.addWidget(t)
        s = QLabel(sub)
        s.setStyleSheet("color:#7b6fa4;font-size:12px;")
        h.addWidget(s)
        h.addStretch(1)


# ---- 分组定义（按 key，而不是索引，抗以后增删） ----
# V1.66 逻辑顺序：身份（我是谁）→ 通道（通不通）→ 数据（同步没同步）
# → 本机（稳不稳）→ 资料（怎么查、怎么用）。每个模块只归一个区，不重复、不缺漏。
GROUPS = [
    ("👤", "账户与授权", "用户名 · 主网清单 · Node Bonus", "#c08a2f",
     ["acct"]),
    # V1.66.7：把「云端部署 / 节点专网 / 云服务商与到期 / 公网端口转发」收成一个入口
    ("☁", "云端与专网", "填云端 IP + 密码 · 一键开通 · 到期提醒", "#2f8fc0",
     ["cloudnet", "cloud", "fwd"]),
    ("🌐", "网络通道", "节点专网 · 节点连接 · 实时流量 · 延迟 · 关联 IP", "#3b6bd6",
     ["private", "conn", "traffic", "latency", "ipmap"]),
    ("⛓", "区块同步", "同步状态 · 核心服务 · 链上账本 · 网络节点", "#1f8f6a",
     ["sync", "service", "chain", "nodes"]),
    ("🖥", "本机系统", "资源 · 断电守护 · 版本 · 合规操作 · 统计通道", "#8a5cf0",
     ["resource", "power", "version", "compliance", "stats"]),
    ("📚", "资料与扩展", "手册 · 技术标准 · AI 开发流程", "#a8621f",
     ["manual", "standard", "board_devflow"]),
    # V1.66.6：五个内容板块单独成组，从「资料与扩展」拆出来
    ("🧩", "扩展功能", "文化与书院 · 公益 · 开源", "#1f7f9a",
     ["board_classics", "board_food", "board_sound", "board_charity",
      "board_shiyin", "board_market"]),
]

# V1.66.6：每组标题与副标题的英文版（英文界面不再残留中文）
_GRP_EN = {
    "账户与授权": ("Account & license",
                 "User · Mainnet checklist · Node Bonus"),
    "云端与专网": ("Cloud & private net",
               "Server IP + password · One-tap tunnel · Expiry"),
    "网络通道": ("Network paths",
               "Tunnel · Peers · Traffic · Latency · IPs"),
    "区块同步": ("Chain sync",
               "Sync state · Core service · Ledger · Network nodes"),
    "本机系统": ("Local system",
               "Resources · Power guard · Version · Compliance · Stats"),
    "资料与扩展": ("Manuals & extras", "Manual · Standards · AI dev flow"),
    "扩展功能": ("Extensions",
               "Culture & academy · Public benefit · Open source"),
    "其他": ("Others", "Ungrouped"),
}


def _key_of(card):
    k = getattr(card, "key", "") or ""
    return str(k).lower()


_FULL_ROW = {"cloudnet"}      # V1.66.7：一键入口卡默认展开，必须独占整行，否则同行折叠卡被拉出空白


def _place(grid, row, cards_list, narrow):
    """把一组卡片两列排开，落单的整行；返回下一行号。"""
    j = 0
    while j < len(cards_list):
        c = cards_list[j]
        if _key_of(c) in _FULL_ROW:
            grid.addWidget(c, row, 0, 1, 1 if narrow else 2, Qt.AlignTop)
            row += 1
            j += 1
            continue
        if narrow:
            grid.addWidget(c, row, 0, 1, 1)
            row += 1
            j += 1
            continue
        if j == len(cards_list) - 1:            # 落单整行，不留空洞
            grid.addWidget(c, row, 0, 1, 2)
            row += 1
            j += 1
            continue
        grid.addWidget(cards_list[j], row, 0, 1, 1)
        grid.addWidget(cards_list[j + 1], row, 1, 1, 1)
        row += 1
        j += 2
    return row


def apply(win, grid, keys=None):
    """按分组重建卡片网格（健康卡仍是整行英雄卡）。

    keys=None 表示"本机体检"模式，显示全部分组；
    传入 keys 列表则只显示这些卡（云部署模式用），其余隐藏。
    """
    cards = getattr(win, "cards", None)
    if not cards:
        return
    narrow = bool(getattr(win, "narrow", False))
    only = None if keys is None else set(keys)
    health = cards[0]
    by_key = {}
    for c in cards[1:]:
        by_key.setdefault(_key_of(c), c)

    # 先全部从网格里摘下来（含上一轮的分组标题）
    while grid.count():
        it = grid.takeAt(0)
        w = it.widget()
        if w is not None:
            w.setParent(None)

    row = 0
    if only is None:
        grid.addWidget(health, row, 0, 1, 1 if narrow else 2, Qt.AlignTop)
        # V1.66：云部署模式下健康卡被 setVisible(False) 藏起来，切回本机体检必须再点亮，
        # 否则重新加进网格也不会自己显示（显式隐藏过的控件不会自动恢复）
        try:
            health.setVisible(True)
        except Exception:  # noqa: BLE001
            pass
        row += 1
    else:
        try:
            health.setVisible(False)
        except Exception:  # noqa: BLE001
            pass

    used = set()
    for icon, title, sub, color, gkeys in GROUPS:
        picked = []
        for k in gkeys:
            if only is not None and k not in only:
                continue
            c = by_key.get(k)
            if c is not None and k not in used:
                used.add(k)
                picked.append(c)
        if not picked:
            continue
        # 单卡分组不再画组标题：卡片自身已有标题，两层同名会显得重复
        if len(picked) > 1:
            grid.addWidget(GroupHeader(icon, title, sub, color), row, 0, 1, 1 if narrow else 2)
            row += 1
        row = _place(grid, row, picked, narrow)

    # 没收进分组的卡（以后新增的）统一放到最后，避免"丢卡"
    rest = [c for c in cards[1:]
            if _key_of(c) not in used and (only is None or _key_of(c) in only)]
    if rest:
        grid.addWidget(GroupHeader("➕", "其他", "未分组", "#4a4a8f"),
                       row, 0, 1, 1 if narrow else 2)
        row += 1
        _place(grid, row, rest, narrow)
        used |= {_key_of(c) for c in rest}

    # 未参与本模式的一律隐藏（云部署模式）
    for c in cards[1:]:
        try:
            c.setVisible(_key_of(c) in used)
        except Exception:  # noqa: BLE001
            pass

    for r in range(grid.rowCount()):
        grid.setRowStretch(r, 0)
        # V1.66.97：每次重排都把行最小高度归零，清掉上一轮「展开过的大卡」留下的
        # 1000+ 行高，否则页面上会空出一大片（用户圈的就是那块空白）
        try:
            grid.setRowMinimumHeight(r, 0)
        except Exception:  # noqa: BLE001
            pass
    try:
        # V1.66.7：网格最大尺寸＝内容尺寸，多余空间不再被 QGridLayout 平均摊到各行
        grid.setSizeConstraint(QLayout.SetFixedSize)   # V1.66.97：网格高度＝内容高度，不再被父布局摊开（消除大块留白）
    except Exception:  # noqa: BLE001
        pass
    try:
        grid.setAlignment(Qt.AlignTop)      # V1.66.7：行紧贴顶部，多余空间不再摊成空白
    except Exception:  # noqa: BLE001
        pass
    for cidx in range(2):
        grid.setColumnStretch(cidx, 0 if (narrow and cidx == 1) else 1)


# ================= 整改意见窗口 =================
# 检查项 key -> 处置建议（中, 英）。与 core.build_advice 的口径保持一致。
_FIX_TIPS = {
    "Docker": ("Docker 引擎未就绪：先启动 Docker Desktop，等鲸鱼图标变绿再重新检测。",
               "Docker engine not ready: start Docker Desktop, wait until the whale icon turns green, then re-check."),
    "Docker 版本": ("Docker 版本读不到：先启动 Docker Desktop，再看「节点镜像」是否有运行中的容器。",
                    "Docker version unreadable: start Docker Desktop, then check whether a node container is running under Images."),
    "Core 版本": ("Core 版本读不到或与镜像不一致：容器可能没跑起来，或镜像标签与 Core 版本不匹配。",
                  "Core version unreadable or mismatched: the container may not be running, or the image tag does not match the Core version."),
    "Pi Desktop": ("Pi Desktop 未安装：只影响桌面端功能，不影响节点。",
                   "Pi Desktop not installed: affects desktop features only, not the node."),
    "端口": ("端口未就绪：确认节点容器处于 Running；容器没起来时端口一定不通。",
             "Ports not ready: make sure the node container is Running; ports stay closed while the container is down."),
    "在线时长": ("容器刚启动或不在运行：节点需要连续运行才有收益，避免频繁重启。",
                 "Container just started or not running: a node needs continuous uptime to earn; avoid frequent restarts."),
    "Peer": ("Peer 数量偏少：检查网络与防火墙，31401-31409 的进出流量要放行。",
             "Low peer count: check network and firewall; allow inbound and outbound traffic on 31401-31409."),
    "专网": ("专网延迟偏高：qset lag 超过 700ms 会让节点出块效率下降，检查带宽与就近节点。",
             "High private-network latency: qset lag above 700 ms lowers block production; check bandwidth and nearby peers."),
    "公网": ("公网链路不通：核对云服务器安全组、端口转发和公网地址是否填对。",
             "Public link unreachable: verify the cloud security group, port forwarding and the public address in Settings."),
    "本地高度": ("本地高度停滞或回退：观察 10 分钟，若一直在几千块以下说明还在追赶，属正常；持续不动再查容器日志。",
                 "Local height stalled or rolled back: watch for 10 minutes; catching up under a few thousand blocks is normal. Check container logs if it stays frozen."),
    "链上高度": ("落后链上高度：节点在追赶账本，等它追上；长时间追不上检查带宽与 Peer。",
                 "Behind the chain: the node is catching up; wait it out, and check bandwidth and peers if it never catches up."),
    "高度": ("高度停滞或回退：观察 10 分钟，若一直在几千块以下说明还在追赶，属正常。",
             "Height stalled or rolled back: watch for 10 minutes; catching up is normal."),
    "磁盘": ("磁盘剩余偏低：清理 Docker 旧镜像与历史日志，保留 20% 以上空间。",
             "Low disk space: clean old Docker images and logs, keep at least 20% free."),
    "内存": ("内存占用偏高：关掉不必要的程序，16GB 是跑节点的舒适线。",
             "High memory usage: close unnecessary programs; 16 GB is comfortable for a node."),
    "CPU": ("CPU 占用偏高：确认是否有其它容器或程序在抢资源。",
            "High CPU usage: check whether other containers or programs are competing."),
    "Pi 云端": ("Pi 官方域名不可达：这是网络层问题，不是本机端口问题。先看解析到的 IP 是否为官方地址，再换到能正常访问 Pi 服务的网络环境。",
                "Pi official domain unreachable: a network-layer issue, not a local port issue. Check the resolved IP first, then use a network that can reach Pi services."),
}

# 结果里的键名 -> 建议表的键名（core 的检查项命名与 build_advice 不完全一致）
_FIX_ALIAS = {
    "网络通": "公网",
    "网络高度": "链上高度",
    "十端口": "端口",
    "入站出站 Peer": "Peer",
    "在线率": "在线时长",
    "Pi 应用": "Pi 云端",
    "应用工作室": "Pi 云端",
    "SoloHost 应用": "Pi 云端",
}

_GENERAL_TIPS = [
    ("隧道与网络软件不要停，停了外网通路立即断；",
     "Never stop the tunnel or network software — the outside path drops instantly."),
    ("节点重启后先看「区块同步」是否 Synced，再看落后块数；",
     "After a restart, check Sync first, then blocks behind."),
    ("数据库每周导出一次备份，避免重装后重新同步；",
     "Export a database backup weekly to avoid a full re-sync after a reinstall."),
    ("换电脑时只带 5 个按钮里的配置向导，不用拷旧目录。",
     "When moving to a new PC, bring only the 5-step wizard — do not copy the old directory."),
]


class ReportDialog(QDialog):
    """把自检里"没通过"的项整理成可复制的技术整改意见。"""

    def __init__(self, parent, results=None, score=None, report=""):
        super().__init__(parent)
        self.en = _is_en()
        self.setWindowTitle("Remediation list" if self.en else "技术整改意见")
        self.resize(880, 620)
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)

        t = QLabel("AihuNode · Remediation list" if self.en else "技术整改意见清单")
        t.setStyleSheet("color:#e8e2ff;font-size:17px;font-weight:800;")
        v.addWidget(t)
        sub = QLabel("Hand these items to your technician. Anything fixable can be fixed directly with ③ Self-check."
                     if self.en else
                     "把这些项交给维护人员即可；能自动修的，直接点面板上的「③ 一键自检自修」。")
        sub.setStyleSheet("color:#8d84a8;font-size:12.5px;")
        v.addWidget(sub)

        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setFont(QFont("Consolas", 10))
        self.txt.setStyleSheet("QTextEdit{background:#120d22;color:#cfc6ec;border:1px solid #3b2c66;"
                               "border-radius:12px;padding:10px;}")
        self.txt.setPlainText(self._build(results, score, report))
        v.addWidget(self.txt, 1)

        row = QHBoxLayout()
        row.setSpacing(10)
        b_copy = QPushButton("📋  Copy all" if self.en else "📋  复制全文")
        b_save = QPushButton("💾  Save as txt" if self.en else "💾  保存为 txt")
        b_close = QPushButton("Close" if self.en else "关闭")
        b_copy.setStyleSheet(_qss_btn("#2f6fe0", "#2fa8ff", "#8ecbff"))
        b_save.setStyleSheet(_qss_btn("#1f8f6a", "#3ad29f", "#7ff0c6"))
        b_close.setStyleSheet(_qss_btn("#3a2b62", "#4a3a7c", "#6b5aa0"))
        for b in (b_copy, b_save, b_close):
            b.setFixedHeight(40)
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b, 1)
        b_copy.clicked.connect(self._copy)
        b_save.clicked.connect(self._save)
        b_close.clicked.connect(self.accept)
        v.addLayout(row)

    # ---- 内容 ----
    def _build(self, results, score, report):
        en = self.en
        lines = ["AihuNode · Remediation list (auto-generated)" if en else "技术整改意见（自动生成）",
                 "=" * 40]
        try:
            if score is not None:
                lines.append(("Score: %s" if en else "体检得分：%s") % score)
                lines.append("")
            # results 是 {检查项key: {...}} 的字典；旧调用方可能传 list
            items = list(results.items()) if isinstance(results, dict) \
                else [(None, r) for r in (results or [])]
            bad = []
            for key, r in items:
                if not isinstance(r, dict):
                    continue
                st = str(r.get("status") or ("ok" if r.get("ok") else "fail"))
                if st not in ("warn", "fail"):
                    continue
                title = (r.get("title") or r.get("name") or key
                         or ("Unnamed check" if en else "未命名项"))
                det = r.get("detail") or r.get("msg") or r.get("info") or ""
                bad.append((key, title, det, st))
            # 异常优先于注意
            bad.sort(key=lambda x: 0 if x[3] == "fail" else 1)
            if not bad:
                lines.append("All checks passed. Nothing to fix."
                             if en else "本次自检全部通过，暂无整改项。")
            else:
                lines.append(("1. Failed items (%d)" if en else "一、未通过项（%d 条）") % len(bad))
                for i, (key, n, det, st) in enumerate(bad, 1):
                    flag = ("FAIL" if st == "fail" else "WARN") if en \
                        else ("异常" if st == "fail" else "注意")
                    lines.append("%d. %s  [%s]" % (i, n, flag))
                    if det:
                        txt = " ".join(str(det).split())[:300]
                        lines.append(("   Issue: " if en else "   现象：") + txt)
                    tip = _FIX_TIPS.get(key) or _FIX_TIPS.get(_FIX_ALIAS.get(key, key))
                    if tip:
                        lines.append(("   Fix: " if en else "   处置：") + (tip[1] if en else tip[0]))
                lines.append("")
                lines.append("2. General advice" if en else "二、通用建议")
                for i, (zh, eng) in enumerate(_GENERAL_TIPS, 1):
                    lines.append("   %d) %s" % (i, eng if en else zh))
        except Exception as e:  # noqa: BLE001
            lines.append(("(failed to build the list: %s)" if en else "（整理报告出错：%s）") % e)
        # 原始报告是中文纯文本，英文模式下不附，避免整段中文
        if report and not en:
            lines.append("")
            lines.append("-" * 40)
            lines.append("原始检测报告：")
            lines.append(str(report)[:6000])
        return "\n".join(lines)

    def _copy(self):
        try:
            QApplication.clipboard().setText(self.txt.toPlainText())
        except Exception:  # noqa: BLE001
            pass

    def _save(self):
        try:
            p, _ = QFileDialog.getSaveFileName(self, "保存整改意见", "技术整改意见.txt", "文本文件 (*.txt)")
            if p:
                with open(p, "w", encoding="utf-8-sig") as f:
                    f.write(self.txt.toPlainText())
        except Exception:  # noqa: BLE001
            pass


# ================= 新手向导 =================
class WizardDialog(QDialog):
    """四步向导：只有"上一步/下一步/一键执行"三个键。"""

    def __init__(self, parent, on_step):
        super().__init__(parent)
        self.on_step = on_step
        self.i = 0
        self.setWindowTitle("新手向导（4 步装好）")
        self.resize(760, 460)
        self.steps = [
            ("第 1 步 · 装环境",
             "点下面「一键执行」，软件会自动：\n"
             "• 检查并拉起 Docker Desktop\n"
             "• 准备好 Pi 节点镜像与容器\n"
             "• 建好数据库盘（路径按本机用户名自动生成）\n\n"
             "完成后本机会出现 testnet2 容器。"),
            ("第 2 步 · 填隧道信息",
             "隧道服务器地址、端口、密钥由你（或维护人员）提供，\n"
             "在「网络通道 → 节点专网 → 专网设置」里填入并导入。\n"
             "密钥只在运行时使用，不写进任何文件。"),
            ("第 3 步 · 连通道",
             "回到本向导点「一键执行」，软件会：\n"
             "• 安装/启动 WireGuard 客户端\n"
             "• 自动写 hosts（让 Pi 域名解析到正确地址）\n"
             "• 逐个域名测通断并给出结果"),
            ("第 4 步 · 自检出报告",
             "点「一键执行」跑完整自检，\n"
             "通过就结束；有未通过项，点面板「④ 技术整改意见」拿清单。"),
        ]
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(12)
        self.lbl_title = QLabel("")
        self.lbl_title.setStyleSheet("color:#e8e2ff;font-size:18px;font-weight:800;")
        v.addWidget(self.lbl_title)
        self.lbl_body = QLabel("")
        self.lbl_body.setWordWrap(True)
        self.lbl_body.setStyleSheet("color:#b3a9d0;font-size:14px;line-height:1.7;")
        v.addWidget(self.lbl_body, 1)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.b_prev = QPushButton("← 上一步")
        self.b_go = QPushButton("一键执行")
        self.b_next = QPushButton("下一步 →")
        self.b_prev.setStyleSheet(_qss_btn("#3a2b62", "#4a3a7c", "#6b5aa0"))
        self.b_go.setStyleSheet(_qss_btn("#2f6fe0", "#2fa8ff", "#8ecbff"))
        self.b_next.setStyleSheet(_qss_btn("#1f8f6a", "#3ad29f", "#7ff0c6"))
        for b in (self.b_prev, self.b_go, self.b_next):
            b.setFixedHeight(42)
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b, 1)
        self.b_prev.clicked.connect(self._prev)
        self.b_next.clicked.connect(self._next)
        self.b_go.clicked.connect(self._run)
        v.addLayout(row)
        self._paint()

    def _paint(self):
        t, b = self.steps[self.i]
        self.lbl_title.setText(t)
        self.lbl_body.setText(b)
        self.b_prev.setEnabled(self.i > 0)
        self.b_next.setEnabled(self.i < len(self.steps) - 1)

    def _prev(self):
        if self.i > 0:
            self.i -= 1
            self._paint()

    def _next(self):
        if self.i < len(self.steps) - 1:
            self.i += 1
            self._paint()

    def _run(self):
        keys = ["env", "tunnel", "tunnel", "check"]
        try:
            self.on_step(keys[self.i])
        except Exception:  # noqa: BLE001
            pass

