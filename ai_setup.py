"""AI 模型设置对话框（v116）

给"谁用谁申请"的用法准备的：每个用户在自己的机器上，
点「⚙ AI 模型设置」→ 选服务商 → 按提示申请 Key → 填进去 → 测试连接 → 保存。

写盘位置与 ai.py 一致：exe 同目录的 settings.json（源码运行时是源码目录）。
字段：ai_base / ai_key / ai_model，任何 OpenAI 兼容的 /chat/completions 接口都行。
"""

import json
import os
import sys
import urllib.error
import urllib.request

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QTextBrowser,
                               QVBoxLayout)

import i18n


def L(zh, en):
    try:
        return en if i18n.is_en() else zh
    except Exception:  # noqa: BLE001
        return zh


C_BG = "#150f2a"
C_CARD = "#1d1536"
C_TEXT = "#e8e2ff"
C_DIM = "#8d84a8"
C_LINE = "#3a2c63"
C_GREEN = "#4be0a0"
C_GOLD = "#ffc247"
C_RED = "#ff6b6b"
C_BLUE = "#5ac8fa"

# 服务商预设：名称、base、model 提示、申请页、申请步骤
PROVIDERS = [
    {
        "name": "豆包方舟（火山引擎）",
        "base": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "ep-xxxxxxxx",
        "apply": "https://console.volcengine.com/ark",
        "steps": [
            "1. 打开火山引擎方舟控制台，用手机号注册并实名（个人认证即可）。",
            "2. 左侧菜单「API Key 管理」→ 新建 API Key → 复制那串以 00 或 UUID 形式的 key。",
            "3. 左侧菜单「在线推理」→ 创建推理接入点 → 选一个 doubao 模型 → 提交。"
            "创建成功后得到 ep- 开头的接入点 ID，把它填到下面的「模型」框。",
            "4. 费用中心充值（通常 10 元能用很久，一次诊断几百 token）。",
            "5. 回到本窗口填好三项 → 点「测试连接」→ 绿色成功 → 保存。",
        ],
    },
    {
        "name": "DeepSeek（深度求索）",
        "base": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "apply": "https://platform.deepseek.com/api_keys",
        "steps": [
            "1. 打开 platform.deepseek.com，注册并登录。",
            "2. 左侧「API keys」→「创建 API key」→ 复制 sk- 开头的串"
            "（只显示一次，先粘到记事本）。",
            "3. 左侧「充值」充一点余额（10 元够用很久）。",
            "4. 回到本窗口：base 和 model 已自动填好，只需粘贴 key → 测试连接 → 保存。",
        ],
    },
    {
        "name": "本地 Ollama（完全离线）",
        "base": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "apply": "https://ollama.com/download",
        "steps": [
            "1. 到 ollama.com 下载 Windows 版并安装（约 700MB）。",
            "2. 打开命令提示符，执行：ollama pull qwen2.5:7b（约 4.7GB，等它下完）。",
            "3. 本窗口里 key 随便填 ollama（本地不校验），保持上面默认的 base 和 model。",
            "4. 测试连接。不需要联网、不花钱，但诊断质量比豆包/DeepSeek 弱一些。",
        ],
    },
    {
        "name": "自定义（任意 OpenAI 兼容接口）",
        "base": "",
        "model": "",
        "apply": "",
        "steps": [
            "1. 向你的服务商拿到三样东西：接口地址（填到 /v1 这一层）、API Key、模型名。",
            "2. 地址只写到 /v1，程序会自动在后面拼 /chat/completions。",
            "3. 填好后点「测试连接」，看返回的是 200 还是 401/404。",
        ],
    },
]


def settings_path():
    """V1.66.83：统一走 cfgpath（%APPDATA%\\AihuNode\\settings.json）。
    以前这里自己找"第一个存在的 settings.json"，通用版刚装好时 exe 目录下没有，
    于是它新建了一个 exe 同目录的 settings.json，而 ai.py 读的是 %APPDATA% 那份，
    结果「测试连接成功 → 保存并关闭 → 点启用还是离线」。只此一处说了算。"""
    try:
        import cfgpath as _cp
        return _cp.config_path()
    except Exception:  # noqa: BLE001
        pass
    dirs = []
    if getattr(sys, "frozen", False):
        dirs.append(os.path.dirname(sys.executable))
    dirs += [os.path.dirname(os.path.abspath(__file__)), os.getcwd()]
    return os.path.join(dirs[0], "settings.json")


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def test_connection(base, key, model, timeout=20):
    """真实发一次最小请求，返回 (ok, 说明文字)。"""
    base = (base or "").strip().rstrip("/")
    if not base or not model:
        return False, L("请先填接口地址和模型名。", "Fill in base URL and model first.")
    url = base + ("" if base.endswith("/chat/completions") else "/chat/completions")
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 8,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer %s" % (key or ""),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(400).decode("utf-8", "replace")
            if r.status == 200 and ("choices" in raw or "content" in raw):
                return True, L("连接成功，模型已可用。", "Connected, model is available.")
            return False, L("返回 200 但内容不是标准回复：%s" % raw[:160],
                            "HTTP 200 but unexpected body: %s" % raw[:160])
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read(300).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        hint = ""
        if e.code == 401:
            hint = L("（Key 不对或已失效）", " (bad or expired key)")
        elif e.code == 404:
            hint = L("（接口地址或模型名写错）", " (wrong base URL or model name)")
        elif e.code == 429:
            hint = L("（额度用完或触发限流）", " (quota or rate limit)")
        return False, "HTTP %d%s %s" % (e.code, hint, detail[:200])
    except Exception as e:  # noqa: BLE001
        return False, L("连不上：%s" % e, "Cannot connect: %s" % e)


class AiSetupDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(L("AI 模型设置", "AI Model Settings"))
        self.setMinimumWidth(620)
        self.setStyleSheet(
            "QDialog{background:%s;}"
            "QLabel{color:%s;}"
            "QLineEdit{background:#120c24;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:7px 10px;font-size:13px;}"
            "QLineEdit:focus{border:1px solid %s;}"
            "QComboBox{background:#120c24;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:6px 10px;font-size:13px;}"
            "QComboBox QAbstractItemView{background:#1b1233;color:%s;"
            "selection-background-color:#5b3aa8;}"
            "QTextBrowser{background:#120c24;color:%s;border:1px solid %s;"
            "border-radius:8px;font-size:12.5px;padding:8px;}"
            "QCheckBox{color:%s;font-size:12px;}"
            % (C_BG, C_TEXT, C_TEXT, C_LINE, C_BLUE, C_TEXT, C_LINE, C_TEXT,
               C_TEXT, C_LINE, C_DIM))
        self._build()
        self._load()

    # ---------- 界面 ----------
    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)

        head = QLabel(L("AI 诊断 · 模型设置", "AI diagnose · model settings"))
        f = QFont(head.font())
        f.setPointSize(13)
        f.setBold(True)
        head.setFont(f)
        head.setStyleSheet("color:%s;font-size:16px;font-weight:800;" % C_GOLD)
        lay.addWidget(head)

        tip = QLabel(L("谁用谁申请：下面每一项都填你自己申请的，程序不会内置也不会外传任何 Key。",
                       "Bring your own key: everything below is yours, nothing is bundled or shared."))
        tip.setWordWrap(True)
        tip.setStyleSheet("color:%s;font-size:12px;" % C_DIM)
        lay.addWidget(tip)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel(L("服务商", "Provider")))
        self.cb = QComboBox()
        for p in PROVIDERS:
            self.cb.addItem(p["name"])
        self.cb.currentIndexChanged.connect(self._on_provider)
        row1.addWidget(self.cb, 1)
        btn_apply = QPushButton(L("打开申请页 ↗", "Open sign-up ↗"))
        btn_apply.setFixedHeight(32)
        btn_apply.setCursor(Qt.PointingHandCursor)
        btn_apply.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2f6fd0,stop:1 #4f9bff);"
            "color:#fff;border:0;border-radius:8px;font-size:12.5px;font-weight:700;padding:0 14px;}"
            "QPushButton:hover{background:#5aa4ff;}")
        btn_apply.clicked.connect(self._open_apply)
        row1.addWidget(btn_apply)
        lay.addLayout(row1)

        self.help = QTextBrowser()
        self.help.setMinimumHeight(120)
        self.help.setMaximumHeight(150)
        self.help.setOpenExternalLinks(True)
        lay.addWidget(self.help)

        lay.addWidget(QLabel(L("接口地址 base（写到 /v1 这一层）", "Base URL (up to /v1)")))
        self.ed_base = QLineEdit()
        self.ed_base.setPlaceholderText("https://api.deepseek.com/v1")
        lay.addWidget(self.ed_base)

        lay.addWidget(QLabel(L("模型名 model", "Model")))
        self.ed_model = QLineEdit()
        self.ed_model.setPlaceholderText("deepseek-chat / ep-xxxxxxxx")
        lay.addWidget(self.ed_model)

        lay.addWidget(QLabel(L("API Key（本机加密保存，不写明文）",
                               "API key (encrypted on this PC, never plain text)")))
        kr = QHBoxLayout()
        self.ed_key = QLineEdit()
        self.ed_key.setEchoMode(QLineEdit.Password)
        self.ed_key.setPlaceholderText("sk-... / 00...")
        kr.addWidget(self.ed_key, 1)
        self.chk_show = QCheckBox(L("显示", "Show"))
        self.chk_show.toggled.connect(self._toggle_key)
        kr.addWidget(self.chk_show)
        lay.addLayout(kr)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color:%s;font-size:12px;" % C_DIM)
        lay.addWidget(self.lbl_status)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color:%s;" % C_LINE)
        lay.addWidget(line)

        btns = QHBoxLayout()
        self.btn_test = QPushButton(L("测试连接", "Test connection"))
        self.btn_clear = QPushButton(L("清空已保存的 Key", "Clear saved key"))
        self.btn_save = QPushButton(L("保存并关闭", "Save and close"))
        self.btn_cancel = QPushButton(L("取消", "Cancel"))
        for b in (self.btn_test, self.btn_clear, self.btn_save, self.btn_cancel):
            b.setFixedHeight(34)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#2a1f4d;color:#e6dbff;border:1px solid #6a4cb0;"
                "border-radius:9px;font-size:13px;font-weight:700;padding:0 16px;}"
                "QPushButton:hover{background:#5b3aa8;color:#fff;}")
        self.btn_save.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #2f8f63,stop:1 #4be0a0);"
            "color:#0c1220;border:0;border-radius:9px;font-size:13px;font-weight:800;padding:0 18px;}"
            "QPushButton:hover{background:#66efb4;}")
        self.btn_test.clicked.connect(self._test)
        self.btn_clear.clicked.connect(self._clear)
        self.btn_save.clicked.connect(self._save)
        self.btn_cancel.clicked.connect(self.reject)
        btns.addWidget(self.btn_test)
        btns.addWidget(self.btn_clear)
        btns.addStretch(1)
        btns.addWidget(self.btn_save)
        btns.addWidget(self.btn_cancel)
        lay.addLayout(btns)

        self.lbl_path = QLabel(L("配置文件：%s" % settings_path(), "Config: %s" % settings_path()))
        self.lbl_path.setStyleSheet("color:%s;font-size:11px;" % C_DIM)
        self.lbl_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lbl_path)

    # ---------- 数据 ----------
    def _load(self):
        cfg = load_json(settings_path())
        base = str(cfg.get("ai_base") or "").strip()
        model = str(cfg.get("ai_model") or "").strip()
        self.ed_base.setText(base)
        self.ed_model.setText(model)
        # V1.66.26：Key 不再从 settings.json 读（那里恒为空串），改从本机加密记忆回填
        _key = str(cfg.get("ai_key") or "").strip()
        try:
            import main as _m
            _key = (_m.secret("ai_key") or "").strip() or _key
        except Exception:  # noqa: BLE001
            pass
        self.ed_key.setText(_key)
        idx = 0
        for i, p in enumerate(PROVIDERS):
            if base and p["base"] and base.startswith(p["base"].rstrip("/")[:28]):
                idx = i
                break
        self.cb.blockSignals(True)
        self.cb.setCurrentIndex(idx)
        self.cb.blockSignals(False)
        self._render_help(idx)
        if not base:
            self._on_provider(idx)

    def _render_help(self, idx):
        p = PROVIDERS[idx]
        steps = "".join("<p style='margin:4px 0;'>%s</p>" % s for s in p["steps"])
        extra = ""
        if p["apply"]:
            extra = ("<p style='margin-top:6px;color:#5ac8fa;'>%s %s</p>"
                     % (L("申请地址：", "Sign-up:"), p["apply"]))
        self.help.setHtml(
            "<div style='color:#e8e2ff;font-size:12.5px;line-height:1.55;'>"
            "<b style='color:#ffc247;'>%s</b>%s%s</div>"
            % (L("怎么申请：", "How to get a key:"), steps, extra))

    def _on_provider(self, idx):
        p = PROVIDERS[idx]
        if p["base"]:
            self.ed_base.setText(p["base"])
        if p["model"]:
            self.ed_model.setText(p["model"])
        self._render_help(idx)
        self.lbl_status.setText("")

    def _open_apply(self):
        p = PROVIDERS[self.cb.currentIndex()]
        if p["apply"]:
            QDesktopServices.openUrl(QUrl(p["apply"]))

    def _toggle_key(self, on):
        self.ed_key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)

    def _test(self):
        self.lbl_status.setStyleSheet("color:%s;font-size:12px;" % C_GOLD)
        self.lbl_status.setText(L("正在连接…", "Connecting…"))
        self.repaint()
        ok, msg = test_connection(self.ed_base.text(), self.ed_key.text(),
                                  self.ed_model.text())
        self.lbl_status.setStyleSheet(
            "color:%s;font-size:12px;font-weight:700;" % (C_GREEN if ok else C_RED))
        self.lbl_status.setText(("✔ " if ok else "✘ ") + msg)
        return ok

    def _clear(self):
        cfg = load_json(settings_path())
        for k in ("ai_key", "ai_base", "ai_model"):
            cfg.pop(k, None)
        save_json(settings_path(), cfg)
        try:
            import main as _m
            _m.set_secret("ai_key", "")
        except Exception:  # noqa: BLE001
            pass
        self.ed_key.setText("")
        self.ed_base.setText("")
        self.ed_model.setText("")
        self.lbl_status.setStyleSheet("color:%s;font-size:12px;" % C_DIM)
        self.lbl_status.setText(L("已清空，回到本地规则诊断。", "Cleared; back to local rules."))

    def _save(self):
        base = self.ed_base.text().strip()
        model = self.ed_model.text().strip()
        key = self.ed_key.text().strip()
        if not (base and model and key):
            self.lbl_status.setStyleSheet("color:%s;font-size:12px;" % C_RED)
            self.lbl_status.setText(L("三项都要填：接口地址、模型名、API Key。",
                                      "All three are required."))
            return
        cfg = load_json(settings_path())
        cfg["ai_base"] = base
        cfg["ai_model"] = model
        # GREEN_V125：API Key 不落盘，只交给主程序内存（main._MEM_SECRETS）。
        try:
            import main as _m
            _m.set_secret("ai_key", key)
            cfg.pop("ai_key", None)
        except Exception:  # noqa: BLE001
            pass
        try:
            save_json(settings_path(), cfg)
        except Exception as e:  # noqa: BLE001
            self.lbl_status.setStyleSheet("color:%s;font-size:12px;" % C_RED)
            self.lbl_status.setText(L("写盘失败：%s" % e, "Cannot write config: %s" % e))
            return
        self.accept()
