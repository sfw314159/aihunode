# -*- coding: utf-8 -*-
"""v123：Pi 账号扫码登录（扫码 → Pi Browser 内确认 → 手机配对查看节点）。

原理：
  1. 桌面端生成一次性登录码，写入 Cloudflare KV（c:<CODE>，状态 wait）；
  2. 二维码内容 = https://<worker>/login?c=<CODE>，用 Pi Browser 扫开；
  3. 页面调用 Pi SDK 的 Pi.authenticate 拿 accessToken，Worker 用 /v2/me 校验后
     把 KV 里这条记录改成 ok + 用户名；
  4. 桌面端轮询同一条记录，拿到 ok 即登录成功，落盘到 %APPDATA%\\PiNodeGuardian\\user.json。

桌面端只走 api.cloudflare.com（本机可达），不依赖 workers.dev 直连。
"""

import io
import json
import os
import secrets
import time

import requests

import auth  # v127：设备令牌（DPAPI 加密）——一次扫码之后自动登录
import bio   # v128：刷脸 = Windows Hello（系统级验证，程序不接触人脸图像）

CF_ACC = "fd26a9bd865afe4420d0c55f6b3b07cd"
AUTH_NS = "12ae2b4404104b839b05dbf0023b28f7"
KV_BASE = ("https://api.cloudflare.com/client/v4/accounts/%s/storage/kv/namespaces/%s/values/"
           % (CF_ACC, AUTH_NS))
VERIFY_URL = "https://api.cloudflare.com/client/v4/user/tokens/verify"
PAGE_BASE = "https://steep-scene-62db.1361590645.workers.dev/login?c="

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # 去掉易混的 I O 0 1

# v140：令牌来源（不再写死在模块里，改为每次现取，支持运行时输入）
#   1) 环境变量 PINODE_CF_TOKEN
#   2) 本进程运行时输入（内存，退出即失）
#   3) %APPDATA%\PiNodeGuardian\cf.dat  —— DPAPI 加密保存，只有本机本用户能解
#   4) %APPDATA%\PiNodeGuardian\cf.json —— 旧版明文（兼容读取，可一键清除）
_OVERRIDE = {"token": ""}


def _cfg_dir():
    """本机凭据目录 —— 通用版跟 settings.json 同处，都在 %APPDATA%\\AihuNode。

    老版本写在 %APPDATA%\\PiNodeGuardian，第一次跑新版把 cf.dat / cf.json 搬过来。
    """
    import cfgpath as _cfgpath
    d = _cfgpath.cfg_dir()
    try:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        old = os.path.join(base, "PiNodeGuardian")
        if os.path.isdir(old):
            import shutil as _sh
            for n in ("cf.dat", "cf.json"):
                s_, t_ = os.path.join(old, n), os.path.join(d, n)
                if os.path.exists(s_) and not os.path.exists(t_):
                    _sh.copy2(s_, t_)
    except Exception:  # noqa: BLE001
        pass
    return d


def _saved_token():
    """读 DPAPI 加密的 cf.dat，失败返回空串。"""
    try:
        raw = auth._dpapi(open(os.path.join(_cfg_dir(), "cf.dat"), "rb").read(), protect=False)
        return (json.loads(raw.decode("utf-8")).get("token") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _legacy_plain_token():
    try:
        with open(os.path.join(_cfg_dir(), "cf.json"), "r", encoding="utf-8") as f:
            return (json.load(f).get("token") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _cf_token():
    t = (os.environ.get("PINODE_CF_TOKEN") or "").strip()
    if t:
        return t
    if _OVERRIDE["token"]:
        return _OVERRIDE["token"]
    t = _saved_token()
    if t:
        return t
    return _legacy_plain_token()


CF_TOKEN = _cf_token()


def current_token():
    global CF_TOKEN
    CF_TOKEN = _cf_token()
    return CF_TOKEN


def token_source():
    """给界面看的一句话：令牌从哪来 / 有没有。不含令牌本身。"""
    if (os.environ.get("PINODE_CF_TOKEN") or "").strip():
        return "环境变量 PINODE_CF_TOKEN"
    if _OVERRIDE["token"]:
        return "本次运行临时输入（退出后失效）"
    if _saved_token():
        return "本机加密保存（%s）" % os.path.join(_cfg_dir(), "cf.dat")
    if _legacy_plain_token():
        return "旧版明文文件 cf.json（建议改为加密保存）"
    return ""


def save_token(tok, persist=True):
    """persist=True → DPAPI 加密写 cf.dat；False → 只在本进程内存里用。
    返回 (ok, 说明)。"""
    tok = (tok or "").strip()
    if not tok:
        return False, "令牌为空"
    if not persist:
        _OVERRIDE["token"] = tok
        current_token()
        return True, "已生效（仅本次运行，未落盘）"
    try:
        blob = auth._dpapi(json.dumps({"token": tok, "ts": int(time.time())},
                                      ensure_ascii=False).encode("utf-8"))
        with open(os.path.join(_cfg_dir(), "cf.dat"), "wb") as f:
            f.write(blob)
    except Exception as e:  # noqa: BLE001
        return False, "保存失败：%s" % e
    _OVERRIDE["token"] = ""
    current_token()
    return True, "已加密保存到本机（只有本机本用户能解开）"


def clear_token():
    """清除本机保存的令牌（环境变量需用户自己删）。"""
    _OVERRIDE["token"] = ""
    for n in ("cf.dat", "cf.json"):
        try:
            os.remove(os.path.join(_cfg_dir(), n))
        except Exception:  # noqa: BLE001
            pass
    current_token()


ERR_NO_TOKEN = ("未配置 Cloudflare 令牌：本机没有登录通道凭证。\n"
                "点「配置登录通道」填入一枚带 Workers KV 读写权限的 API Token 即可。")
ERR_BAD_TOKEN = ("令牌无效或权限不足（Cloudflare 明确返回鉴权失败）。\n"
                 "多为：令牌已撤销/过期、令牌没勾「Workers KV Storage:Edit」、或账户与命名空间不匹配。")
ERR_OFFLINE = "连不上 api.cloudflare.com（网络原因），稍后重试或换个网络。"
ERR_KV = "令牌有效，但写入 KV 被拒绝：请确认令牌带 Workers KV 写权限、命名空间 ID 无误。"


def preflight(tok=None, timeout=8):
    """先判「有没有令牌 / 令牌好不好 / 网络通不通」，三类分开，不再一律甩给网络。
    返回 (ok, kind, msg)；kind ∈ ok / no_token / bad_token / offline。"""
    t = (tok if tok is not None else current_token()) or ""
    t = t.strip()
    if not t:
        return False, "no_token", ERR_NO_TOKEN
    try:
        r = requests.get(VERIFY_URL, headers={"Authorization": "Bearer " + t}, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return False, "offline", "%s（%s）" % (ERR_OFFLINE, e)
    if r.status_code == 200:
        try:
            if (r.json() or {}).get("result", {}).get("status", "active") != "active":
                return False, "bad_token", ERR_BAD_TOKEN
        except Exception:  # noqa: BLE001
            pass
        return True, "ok", "令牌有效"
    if r.status_code in (401, 403):
        return False, "bad_token", ERR_BAD_TOKEN
    return False, "offline", "Cloudflare 返回 HTTP %s，稍后重试" % r.status_code


def _headers():
    return {"Authorization": "Bearer " + current_token()}


def user_file():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "PiNodeGuardian")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(d, "user.json")


def load_user():
    """返回 {'username':..., 'uid':..., 'ts':...}，未登录返回 None。"""
    try:
        with open(user_file(), "r", encoding="utf-8") as f:
            u = json.load(f)
        if isinstance(u, dict) and u.get("username"):
            return u
    except Exception:  # noqa: BLE001
        pass
    return None


def save_user(username, uid):
    u = {"username": username, "uid": uid or "", "ts": int(time.time())}
    try:
        with open(user_file(), "w", encoding="utf-8") as f:
            json.dump(u, f, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        pass
    return u


def logout():
    try:
        os.remove(user_file())
    except Exception:  # noqa: BLE001
        pass


def new_code():
    return "".join(secrets.choice(_ALPHABET) for _ in range(6))


def kv_write(code, payload):
    r = requests.put(KV_BASE + "c:" + code, headers=_headers(),
                     data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                     timeout=12)
    return r


def kv_read(code):
    try:
        r = requests.get(KV_BASE + "c:" + code, headers=_headers(), timeout=12)
        if r.status_code == 404:
            return {"s": "none"}
        if not r.ok:
            return {"s": "error", "err": "HTTP %s" % r.status_code}
        return json.loads(r.text or "{}")
    except Exception as e:  # noqa: BLE001
        return {"s": "error", "err": str(e)}


class LoginError(RuntimeError):
    """带原因分类的失败：kind ∈ no_token / bad_token / offline / kv / other。
    界面据此给出「下一步该点哪个按钮」，而不是一句空话。"""

    def __init__(self, msg, kind="other"):
        super().__init__(msg)
        self.kind = kind


def start_login():
    """生成登录码并写入 KV，返回 (code, url)。失败抛 LoginError（原因分开说，不再一律怪网络）。"""
    ok, kind, msg = preflight()
    if not ok:
        raise LoginError(msg, kind)
    last = ""
    for _ in range(3):
        code = new_code()
        try:
            r = kv_write(code, {"s": "wait", "t": int(time.time() * 1000)})
        except Exception as e:  # noqa: BLE001
            last = "写入超时/中断（%s）" % e
            continue
        if r.ok:
            return code, PAGE_BASE + code
        if r.status_code in (401, 403):
            raise LoginError(ERR_KV, "kv")
        last = "HTTP %s" % r.status_code
    raise LoginError("云端写入没成功（%s），点「刷新二维码」重试。" % (last or "原因不明"), "other")


def poll(code):
    return kv_read(code)


def make_qr_pixmap(text, px=340):
    """本地生成二维码；两级实现互为兜底，都不可用时返回 None（界面降级只显示登录码）。

    v1.66.90：主用 qrcode（与「手机看板」弹窗同一套，打包里本来就有），segno 作兜底；
    四周留 4 个模块静区、模块按整数倍放大，避免缩放插值把码点糊掉导致手机扫不出。
    """
    if not text:
        return None
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage, QPixmap
    except Exception:  # noqa: BLE001
        return None
    # ① qrcode（首选）
    try:
        import qrcode
        q = qrcode.QRCode(border=4, box_size=1,
                          error_correction=qrcode.constants.ERROR_CORRECT_M)
        q.add_data(text)
        q.make(fit=True)
        m = q.get_matrix()
        n = len(m)
        img = QImage(n, n, QImage.Format_RGB32)
        img.fill(QColor("#ffffff"))
        dark = QColor("#120726")
        for y, row in enumerate(m):
            for x, v in enumerate(row):
                if v:
                    img.setPixelColor(x, y, dark)
        k = max(2, int(px) // max(n, 1))
        return QPixmap.fromImage(img.scaled(n * k, n * k, Qt.IgnoreAspectRatio,
                                            Qt.FastTransformation))
    except Exception:  # noqa: BLE001
        pass
    # ② segno（兜底）
    try:
        import io
        import segno
        buf = io.BytesIO()
        qr = segno.make(text, error="m")
        try:
            base = qr.symbol_size(scale=1, border=4)[0]
        except Exception:  # noqa: BLE001
            base = 37
        scale = max(2, int(px // max(base, 1)))
        qr.save(buf, kind="png", scale=scale, border=4,
                dark="#120726", light="#ffffff")
        buf.seek(0)
        pm = QPixmap()
        if pm.loadFromData(buf.getvalue(), "PNG") and not pm.isNull():
            return pm
    except Exception:  # noqa: BLE001
        pass
    return None


# ---------------------------------------------------------------- 分层说明（给第一次用的人）
ACTION = {
    "no_token": "把钥匙粘到上面的黄框里 → 点「保存 · 出二维码」（只做一次）",
    "bad_token": "钥匙不对：把新的粘进上面的黄框，再点「保存 · 出二维码」",
    "offline": "网络不通：换个网络，再点「刷新二维码」",
    "kv": "钥匙有效但缺写权限：换一枚带 Workers KV 编辑权限的钥匙",
    "other": "点「刷新二维码」重试一次",
}

HELP_MORE = (
    "【第 1 层 · 这是干什么的】\n"
    "程序要在网上留一张小纸条，手机上扫一下，就能认出「这台电脑是你家的节点」。纸条放在一个公用信箱里"
    "（Cloudflare 的 KV 存储）。\n\n"
    "【第 2 层 · 为什么要粘一串钥匙】\n"
    "往公用信箱放纸条，信箱要验钥匙。那串令牌就是钥匙，只在你本机加密保存，不上传、不写明文。\n\n"
    "【第 3 层 · 具体怎么办（一生只做一次）】\n"
    "① 浏览器打开 dash.cloudflare.com，登录你自己的账号；\n"
    "② 右上头像 → My Profile → API Tokens → Create Token；\n"
    "③ 选模板 Workers KV Storage，权限改成 Edit，账户选你自己，Create；\n"
    "④ 复制那一长串，粘到上面的黄框里 → 点「保存 · 出二维码」。\n\n"
    "【第 4 层 · 还是不想弄】\n"
    "这串钥匙本来就不该让普通用户碰。往后会改成「桌面直接请中转页去发纸条」，你只管拿手机扫，"
    "一把钥匙都不用管。现在这版先用着，能扫码就行。"
)


def _en_tok_src(s):
    """钥匙来源的中文说明 -> 英文。认不出来原样返回。"""
    import re as _re
    s = s or ""
    if s.startswith("环境变量"):
        return "environment variable PINODE_CF_TOKEN"
    if s.startswith("本次运行临时输入"):
        return "typed for this run only (gone after exit)"
    m = _re.match(r"本机加密保存（(.+)）$", s)
    if m:
        return "encrypted on this machine (%s)" % m.group(1)
    if s.startswith("旧版明文文件"):
        return "legacy plain-text file cf.json (switch to encrypted storage)"
    return s


def _en_tok_msg(m):
    """令牌校验 / 保存的中文提示 -> 英文。"""
    m = m or ""
    if m.startswith("保存失败："):
        return "Save failed: " + m[len("保存失败："):]
    if m.startswith("令牌为空"):
        return "Token is empty"
    if m.startswith("已生效"):
        return "Active for this run only (not saved to disk)"
    if m.startswith("已加密保存到本机"):
        return "Saved encrypted on this machine (only this Windows user can open it)"
    return m


def _en_auth_text(t):
    """auth.state() 的中文状态句 -> 英文。"""
    import re as _re
    t = t or ""
    m = _re.match(r"已登录 · 本机免扫（令牌有效，还剩 (\d+) 天）", t)
    if m:
        return "Signed in · no scan needed on this machine (token valid, %s day(s) left)" % m.group(1)
    if t.startswith("已登录 · 换了一台电脑"):
        return "Signed in · different computer, scan again to bind"
    if t.startswith("令牌已过期"):
        return "Token expired (30 days), scan again"
    if t.startswith("未登录"):
        return "Not signed in · please scan"
    return t


def L(zh, en):
    """按当前界面语言返回中文或英文。"""
    try:
        import i18n
        return en if i18n.is_en() else zh
    except Exception:  # noqa: BLE001
        return zh


ACTION_EN = {
    "no_token": "Paste the key into the yellow box above, then press Save · show QR (once only)",
    "bad_token": "Wrong key: paste the new one into the yellow box, then press Save · show QR",
    "offline": "No network: switch network, then press Refresh QR",
    "kv": "Key is valid but lacks write permission: use a key with Workers KV edit permission",
    "other": "Press Refresh QR to try again",
}

HELP_MORE_EN = (
    "[Layer 1 - what this does]\n"
    "The program leaves a small note online; scanning it with your phone is how the phone recognises "
    "\"this PC is your node\". The note sits in a shared mailbox (Cloudflare KV storage).\n\n"
    "[Layer 2 - why a key string is needed]\n"
    "Writing to the shared mailbox requires a key. That token is the key; it is stored encrypted on this "
    "machine only, never uploaded, never written in plain text.\n\n"
    "[Layer 3 - how to do it (once in a lifetime)]\n"
    "1. Open dash.cloudflare.com in a browser and sign in to your own account;\n"
    "2. Top-right avatar -> My Profile -> API Tokens -> Create Token;\n"
    "3. Pick the Workers KV Storage template, set the permission to Edit, choose your own account, Create;\n"
    "4. Copy the long string, paste it into the yellow box above, then press Save · show QR.\n\n"
    "[Layer 4 - what if I really do not want to]\n"
    "A normal user should not have to touch this token at all. Later versions will let the desktop ask a "
    "relay page to post the note, so you only scan with your phone and never manage a key. This release "
    "still works fine as long as the scan succeeds."
)


# ---------------------------------------------------------------- 界面
def build_pane_class():
    """延迟导入 Qt，避免主程序 import 阶段互相牵连。"""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                                   QPushButton, QFrame, QLineEdit)

    C_DIM = "#9a90b8"
    C_TEXT = "#efe9ff"
    C_OK = "#4be0a0"
    C_WARN = "#ffc247"

    class LoginPane(QWidget):
        want_size = (760, 720)

        def __init__(self, main=None):
            super().__init__()
            self.main = main
            self.code = ""
            self.url = ""
            self._pm = None
            self._err = ""
            self._err_kind = ""
            self._u = load_user()

            lay = QVBoxLayout(self)
            lay.setContentsMargins(22, 18, 22, 18)
            lay.setSpacing(12)

            self.lbl_state = QLabel("")
            self.lbl_state.setWordWrap(True)
            self.lbl_state.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_TEXT)
            lay.addWidget(self.lbl_state)

            self.lbl_tip = QLabel("")
            self.lbl_tip.setWordWrap(True)
            self.lbl_tip.setStyleSheet("font-size:12.5px;color:%s;line-height:1.7;" % C_DIM)
            lay.addWidget(self.lbl_tip)

            # v141：一层一层说清楚——先一句话「该点哪个按钮」，看不懂再展开三段解释
            self.lbl_doit = QLabel("")
            self.lbl_doit.setWordWrap(True)
            self.lbl_doit.setStyleSheet("font-size:13.5px;font-weight:800;color:%s;" % C_OK)
            lay.addWidget(self.lbl_doit)

            self.btn_more = QPushButton(L("看不懂？点这里，一层一层讲给你听",
                                          "Confused? Tap here for a step-by-step explanation"))
            self.btn_more.setCursor(Qt.PointingHandCursor)
            self.btn_more.setFlat(True)
            self.btn_more.setStyleSheet(
                "QPushButton{background:transparent;border:none;color:#8b6bff;"
                "font-size:12px;text-align:left;padding:2px 0;}")
            self.btn_more.clicked.connect(self._toggle_more)
            lay.addWidget(self.btn_more, 0, Qt.AlignLeft)

            self.lbl_more = QLabel("")
            self.lbl_more.setWordWrap(True)
            self.lbl_more.setVisible(False)
            self.lbl_more.setStyleSheet(
                "font-size:12.5px;color:%s;line-height:1.75;background:rgba(110,84,180,0.12);"
                "border:1px solid #3a2a5c;border-radius:10px;padding:10px;" % C_DIM)
            lay.addWidget(self.lbl_more)

            # v141：令牌就摆在页面上，不弹窗、不套层——看到框就粘贴，看到一个按钮就点
            self.box_tok = QFrame()
            self.box_tok.setStyleSheet(
                "QFrame{background:rgba(255,194,71,0.10);border:1px solid #6b5320;border-radius:12px;}")
            tv = QVBoxLayout(self.box_tok)
            tv.setContentsMargins(16, 12, 16, 12)
            tv.setSpacing(8)
            self.lbl_tok = QLabel(L("这台电脑还没接上你的手机。把「钥匙」粘到下面，只做这一次。",
                                    "This PC is not linked to your phone yet. Paste the key below - once only."))
            self.lbl_tok.setWordWrap(True)
            self.lbl_tok.setStyleSheet("color:#ffc247;font-size:13px;font-weight:700;border:0;")
            tv.addWidget(self.lbl_tok)
            self.ed_tok = QLineEdit()
            self.ed_tok.setEchoMode(QLineEdit.Password)
            self.ed_tok.setPlaceholderText(L("把钥匙粘贴到这里（Ctrl+V 就行）",
                                             "Paste the key here (Ctrl+V is enough)"))
            self.ed_tok.setMinimumHeight(38)
            self.ed_tok.setStyleSheet(
                "QLineEdit{background:#241640;color:#fff;border:1px solid #4a3373;border-radius:9px;"
                "padding:8px 10px;font-size:13px;}")
            tv.addWidget(self.ed_tok)
            self.btn_tok_save = QPushButton(L("保存 · 出二维码", "Save · show QR"))
            self.btn_tok_save.setMinimumHeight(38)
            self.btn_tok_save.setCursor(Qt.PointingHandCursor)
            self.btn_tok_save.setStyleSheet(
                "QPushButton{background:#7a5cff;color:#fff;border:0;border-radius:9px;"
                "font-size:14px;font-weight:800;}"
                "QPushButton:hover{background:#8f74ff;}")
            self.btn_tok_save.clicked.connect(self._save_tok)
            tv.addWidget(self.btn_tok_save)
            self.lbl_tok_msg = QLabel("")
            self.lbl_tok_msg.setWordWrap(True)
            self.lbl_tok_msg.setStyleSheet("color:#ffc247;font-size:12px;border:0;")
            tv.addWidget(self.lbl_tok_msg)
            self.lbl_tok_how = QLabel(L(
                "钥匙从哪来：找发你这套软件的人要一串，粘上就完事。\n"
                "自己会弄的：Cloudflare 后台 → 我的资料 → API 令牌 → 创建 → 模板选「Workers KV Storage」编辑 → 复制。",
                "Where the key comes from: ask whoever gave you this app for a key string and paste it - that is all.\n"
                "If you prefer DIY: Cloudflare dashboard → My Profile → API Tokens → Create → template "
                "Workers KV Storage with Edit permission → copy."))
            self.lbl_tok_how.setWordWrap(True)
            self.lbl_tok_how.setStyleSheet("color:#9a90b8;font-size:11.5px;line-height:1.7;border:0;")
            tv.addWidget(self.lbl_tok_how)
            lay.addWidget(self.box_tok)

            box = QFrame()
            box.setStyleSheet("background:#ffffff;border-radius:14px;")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 12, 12, 12)
            self.lbl_qr = QLabel(L("二维码", "QR code"))
            self.lbl_qr.setAlignment(Qt.AlignCenter)
            self.lbl_qr.setMinimumSize(300, 300)
            self.lbl_qr.setStyleSheet("color:#888;font-size:14px;")
            bl.addWidget(self.lbl_qr, 0, Qt.AlignCenter)
            lay.addWidget(box, 0, Qt.AlignHCenter)

            self.lbl_code = QLabel("")
            self.lbl_code.setAlignment(Qt.AlignCenter)
            self.lbl_code.setStyleSheet(
                "font-size:24px;font-weight:800;letter-spacing:6px;color:%s;" % C_WARN)
            lay.addWidget(self.lbl_code)

            self.lbl_url = QLabel("")
            self.lbl_url.setAlignment(Qt.AlignCenter)
            self.lbl_url.setWordWrap(True)
            self.lbl_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.lbl_url.setStyleSheet("font-size:11.5px;color:%s;" % C_DIM)
            lay.addWidget(self.lbl_url)

            row = QHBoxLayout()
            row.setSpacing(10)
            self.btn_new = QPushButton(L("刷新二维码", "Refresh QR"))
            self.btn_face = QPushButton(L("🙂 刷脸登录", "🙂 Face sign-in"))
            self.btn_copy = QPushButton(L("复制链接", "Copy link"))
            self.btn_lock = QPushButton(L("🔒 本机口令", "🔒 Local passcode"))
            self.btn_out = QPushButton(L("退出登录", "Log out"))
            for b in (self.btn_new, self.btn_face, self.btn_copy, self.btn_lock, self.btn_out):
                b.setFixedHeight(36)
                b.setCursor(Qt.PointingHandCursor)
                b.setStyleSheet(
                    "QPushButton{background:rgba(110,84,180,0.20);color:#e2d9ff;border:1px solid #4a3373;"
                    "border-radius:10px;font-size:13.5px;font-weight:700;padding:0 14px;}"
                    "QPushButton:hover{background:rgba(139,107,255,0.38);color:#fff;}")
            self.btn_new.clicked.connect(self.start)
            self.btn_face.clicked.connect(self.face_login)
            self.btn_copy.clicked.connect(self.copy_url)
            self.btn_lock.clicked.connect(self.open_lock)
            self.btn_out.clicked.connect(self.do_logout)
            row.addStretch(1)
            row.addWidget(self.btn_new)
            row.addWidget(self.btn_face)
            row.addWidget(self.btn_copy)
            row.addWidget(self.btn_lock)
            row.addWidget(self.btn_out)
            row.addStretch(1)
            lay.addLayout(row)
            lay.addStretch(1)

            self.timer = QTimer(self)
            self.timer.setInterval(2500)
            self.timer.timeout.connect(self.check)

            # v128：刷脸（Windows Hello）结果轮询
            self._face = {"done": False, "ok": False, "why": ""}
            self._face_timer = QTimer(self)
            self._face_timer.setInterval(600)
            self._face_timer.timeout.connect(self._face_poll)

            # v129：二维码生成结果轮询（后台线程申请登录码）
            self._gen = {"done": True, "code": "", "url": "", "err": ""}
            self._gen_timer = QTimer(self)
            self._gen_timer.setInterval(400)
            self._gen_timer.timeout.connect(self._gen_poll)

            self.render()
            if not self._u:
                QTimer.singleShot(120, self.start)

        # ---------------- 渲染
        def open_lock(self):
            """v146：本机登录账号（Windows 账户加密）—— 设置 / 修改 / 重置。"""
            try:
                import localacct
                localacct.account_dialog(self, first_run=not localacct.exists())
                self.render()
            except Exception as ex:  # noqa: BLE001
                try:
                    from PySide6.QtWidgets import QMessageBox
                    QMessageBox.warning(self, L("本机登录账号", "Local account"), str(ex))
                except Exception:  # noqa: BLE001
                    pass

        def _toggle_more(self):
            """看不懂就点开：一层一层讲清楚，讲完再收起。"""
            self._more_open = not getattr(self, "_more_open", False)
            self.lbl_more.setVisible(self._more_open)
            self.btn_more.setText((L("收起说明 ▲", "Collapse ▲") if self._more_open
                                   else L("看不懂？点这里，一层一层讲给你听 ▾",
                                          "Confused? Tap here for a step-by-step explanation ▾")))

        def render(self):
            from PySide6.QtGui import QPixmap
            self._u = load_user()
            try:
                _st = auth.state()
            except Exception:  # noqa: BLE001
                _st = {"text": "", "ip": "", "last_ip": "", "ip_seen": False}
            _en = bool(L("", "1"))
            _dev = ((("\n\nDevice token:\n%s" if _en else "\n\n—— 设备令牌 ——\n%s")
                     % (_en_auth_text(_st.get("text", "")) if _en else _st.get("text", ""))).rstrip())
            if _st.get("ip"):
                _dev += (("\nExit IP this session: %s (last: %s%s)" if _en else "\n本次出口 IP：%s（上次：%s%s）") % (
                    _st.get("ip"), _st.get("last_ip") or ("none" if _en else "无"),
                    "" if _st.get("ip_seen") else ("; a changed IP does not affect the identity" if _en
                                                   else "，IP 变了不影响身份")))
            if self._u:
                self.lbl_state.setText(L("✅ 已登录：%s", "✅ Signed in: %s") % self._u.get("username"))
                self.lbl_state.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_OK)
                self.lbl_tip.setText(L(
                    "这个 Pi 账号已与本机守护神绑定。手机可用同一账号在 Pi Browser 里查看本机节点状态；"
                    "换账号请点「退出登录」后重新扫码。",
                    "This Pi account is now bound to this Guardian. On your phone you can use the same account "
                    "in Pi Browser to view this node's status; to switch accounts press Log out and scan again.")
                    + _dev)
                self.lbl_qr.setPixmap(QPixmap())
                self.lbl_qr.setText(L("已登录", "Signed in"))
                self.lbl_qr.setStyleSheet("color:#4be0a0;font-size:20px;font-weight:800;")
                self.lbl_code.setText("")
                self.lbl_url.setText("")
                self.lbl_doit.setText(L("已登录，不用再操作。换账号才需要重新扫码。",
                                        "Signed in - nothing more to do. Scanning again is only needed to switch accounts."))
                self.lbl_tip.setText(L(
                    "本机已记住你（%s）：下次开程序自动登录，不用再扫码。\n"
                    "手机可用同一账号在 Pi Browser 里查看本机节点状态；换账号请点「退出登录」。",
                    "This machine remembers you (%s): next launch signs in automatically, no scan needed.\n"
                    "On your phone you can use the same account in Pi Browser to view this node's status; "
                    "to switch accounts press Log out.")
                    % self._u.get("username") + _dev)
                self.box_tok.setVisible(False)
                self.btn_new.setEnabled(True)
                self.timer.stop()
                return
            self.lbl_state.setText(L("未登录 · 请用手机扫码", "Not signed in · scan with your phone"))
            self.lbl_state.setStyleSheet("font-size:15px;font-weight:700;color:%s;" % C_TEXT)
            _ts = token_source()
            self.lbl_tip.setText(L(
                "① 手机打开 Pi Browser → 扫描下方二维码（或粘贴链接打开）；\n"
                "② 页面里点「用 Pi 账号登录」，在 Pi 弹出的授权框里确认；\n"
                "③ 电脑这边会自动变成「已登录」，并且记下发一枚设备令牌——下次开程序不用再扫。\n"
                "二维码 15 分钟内有效。",
                "1) Open Pi Browser on your phone → scan the QR below (or paste the link to open it);\n"
                "2) On that page press \"Sign in with Pi\" and confirm in the Pi authorization dialog;\n"
                "3) This PC switches to \"Signed in\" automatically and records one device token - next launch "
                "needs no scan.\nThe QR stays valid for 15 minutes.")
                + _dev)
            self.lbl_more.setText(HELP_MORE_EN if _en else HELP_MORE)
            # 没钥匙就把「钥匙框」摆在最显眼的位置；有钥匙就收起，只留一句提示
            self.box_tok.setVisible(not _ts)
            self.lbl_tok.setText((L("这台电脑还没接上你的手机。把「钥匙」粘到下面，只做这一次。",
                                    "This PC is not linked to your phone yet. Paste the key below - once only.")
                                  if not _ts else L("钥匙已在本机加密保存。",
                                                    "The key is already stored encrypted on this machine.")))
            if _ts:
                self.lbl_tok_msg.setText(L("当前钥匙来源：%s（想换就点「退出登录」后重填）",
                                           "Current key source: %s (press Log out to replace it)")
                                         % (_en_tok_src(_ts) if _en else _ts))
            if getattr(self, "_err", "") and not self.code:
                self.lbl_state.setText(L("未登录 · 二维码没生成出来", "Not signed in · QR was not generated"))
                self.lbl_doit.setText(((ACTION_EN if _en else ACTION).get(getattr(self, "_err_kind", ""),
                                                "Press Refresh QR below to retry" if _en else "点下面「刷新二维码」重试")))
                self.lbl_tip.setText(L("原因：%s\n%s", "Reason: %s\n%s") % (self._err, _dev))
                _k = getattr(self, "_err_kind", "")
                _why = {
                    "no_token": L("这台电脑还没填「钥匙」", "No key on this PC"),
                    "bad_token": L("「钥匙」无效或权限不够", "Key invalid or lacks permission"),
                    "offline": L("连不上网", "No network"),
                    "kv": L("通道那边回了个错", "The channel returned an error"),
                }.get(_k, L("二维码没生成出来", "QR was not generated"))
                _what = {
                    "no_token": L("把钥匙粘到上面的黄框里\n→ 点「保存 · 出二维码」",
                                  "Paste the key into the yellow box above\n→ press Save · show QR"),
                    "bad_token": L("重新粘一枚带 Workers KV 读写权限的令牌\n→ 点「保存 · 出二维码」",
                                   "Paste a token with Workers KV read/write\n→ press Save · show QR"),
                    "offline": L("网络恢复后点下面「刷新二维码」", "Restore network, then press Refresh QR"),
                }.get(_k, L("点下面「刷新二维码」重试；还不行就换一把钥匙",
                             "Press Refresh QR; if it still fails, replace the key"))
                self.lbl_qr.setText("%s\n\n%s" % (_why, _what))
                self.lbl_qr.setStyleSheet("color:#333;font-size:14px;line-height:1.6;")
            elif _ts:
                self.lbl_doit.setText(L("下一步：手机扫下面的二维码（15 分钟内有效）",
                                        "Next: scan the QR below with your phone (valid for 15 minutes)"))
            else:
                self.lbl_doit.setText(L("第 1 步，只做一次：把钥匙粘到上面的黄框里 → 点「保存 · 出二维码」",
                                        "Step 1, once only: paste the key into the yellow box above → press Save · show QR"))
            self.btn_new.setEnabled(True)

        def _save_tok(self):
            """v141：粘上钥匙 → 点一个按钮 → 验证 → 保存 → 直接出二维码。"""
            from PySide6.QtWidgets import QApplication
            tok = self.ed_tok.text().strip()
            if not tok:
                self.lbl_tok_msg.setText(L("框里还是空的，先把钥匙粘进来（Ctrl+V）。",
                                           "The box is still empty - paste the key first (Ctrl+V)."))
                return
            self.btn_tok_save.setEnabled(False)
            self.lbl_tok_msg.setText(L("正在验证…", "Verifying…"))
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                ok, kind, m = preflight(tok)
            finally:
                QApplication.restoreOverrideCursor()
            self.btn_tok_save.setEnabled(True)
            if not ok:
                self.lbl_tok_msg.setText(_en_tok_msg(m) if L("", "1") else m)
                return
            ok2, m2 = save_token(tok, persist=True)
            if not ok2:
                self.lbl_tok_msg.setText(_en_tok_msg(m2) if L("", "1") else m2)
                return
            self.lbl_tok_msg.setText("")
            self.ed_tok.clear()
            self._err = ""
            self._err_kind = ""
            self.render()
            self.start()

        def start(self):
            import threading
            if not self._gen.get("done", True):
                return
            self.btn_new.setEnabled(False)
            self.lbl_state.setText(L("正在生成二维码…", "Generating the QR code…"))
            self.lbl_tip.setText(L("正在向云端申请登录码，几秒就好；卡住就点「刷新二维码」。",
                                   "Requesting a login code from the cloud - just a few seconds; "
                                   "if it hangs, press Refresh QR."))
            self._gen = {"done": False, "code": "", "url": "", "err": ""}

            def _run():
                try:
                    c, u = start_login()
                    self._gen.update({"done": True, "code": c, "url": u, "err": ""})
                except Exception as e:  # noqa: BLE001
                    self._gen.update({"done": True, "code": "", "url": "", "err": str(e), "kind": getattr(e, "kind", "other")})

            threading.Thread(target=_run, daemon=True).start()
            self._gen_timer.start()

        def _gen_poll(self):
            g = self._gen
            if not g.get("done"):
                return
            self._gen_timer.stop()
            self.btn_new.setEnabled(True)
            if g.get("err"):
                self._err = g["err"]
                self._err_kind = g.get("kind", "")
                self.code, self.url = "", ""
                self.lbl_state.setText(L("❌ 二维码没生成", "❌ QR code not generated"))
                self.lbl_tip.setText(g["err"])
                self.render()
                return
            self._err = ""
            self.code, self.url = g["code"], g["url"]
            self._qr_ts = time.time()          # v141：记住出码时间，快过期时自动换新
            self.lbl_code.setText(self.code)
            self.lbl_url.setText(self.url)
            self._pm = make_qr_pixmap(self.url)
            if self._pm is not None:
                self.lbl_qr.setPixmap(self._pm)
            else:
                self.lbl_qr.setStyleSheet("color:#888;font-size:13px;")
                self.lbl_qr.setText(L("（本机缺二维码组件）\n请在 Pi Browser\n手动打开下面的链接",
                                          "(QR component missing on this PC)\nOpen the link below\nmanually in Pi Browser"))
            self.render()                 # 回到完整说明（含设备令牌状态）
            self.timer.start()

        def check(self):
            if not self.code:
                self.timer.stop()
                return
            # v141：二维码 15 分钟过期，剩 3 分钟就自动换新，不让人对着过期码白扫
            if getattr(self, "_qr_ts", 0) and time.time() - self._qr_ts > 720:
                self.lbl_tip.setText(L("二维码快到时间了，已自动换一张新的，扫新这张就行。",
                                        "This QR is about to expire; a fresh one was generated — scan the new one."))
                self.start()
                return
            st = poll(self.code)
            s = st.get("s")
            if s == "ok":
                self.timer.stop()
                _u = st.get("username") or L("(未命名)", "(unnamed)")
                _uid = st.get("uid") or ""
                save_user(_u, _uid)
                try:
                    auth.record_login(_uid or _u, "pi")   # v127：发设备令牌，下次自动登录
                except Exception:  # noqa: BLE001
                    pass
                self.render()
                self.lbl_tip.setText(
                    L("登录完成：%s。手机端已配对，可在 Pi Browser 里查看本机节点。"
                      % (st.get("username") or ""),
                      "Signed in: %s. The phone is paired; check this node in Pi Browser."
                      % (st.get("username") or "")))
                try:
                    if self.main is not None:
                        for c in getattr(self.main, "cards", []):
                            if getattr(c, "key", "") == "login":
                                c.refresh(None)
                except Exception:  # noqa: BLE001
                    pass
            elif s == "error":
                self.lbl_tip.setText(L("轮询失败（%s），稍后自动重试…" % st.get("err", ""),
                                        "Polling failed (%s); retrying automatically…" % st.get("err", "")))

        # ---------------- v128：刷脸（Windows Hello）
        def face_login(self):
            import threading
            st = auth.state()
            _dev = L("\n设备令牌：%s" % st.get("text", ""), "\nDevice token: %s" % st.get("text", ""))
            if not st.get("uid"):
                self.lbl_tip.setText(
                    L("还没绑定身份：请先用手机扫码登录一次，这台机器就记住了；"
                      "以后在这台机器上可以直接刷脸，不用再扫码。",
                      "No identity bound yet: scan the QR with your phone once and this machine will "
                      "remember you; after that you can sign in with face unlock, no rescanning.") + _dev)
                return
            ok, why = bio.available()
            if not ok:
                self.lbl_tip.setText(L("刷脸登录不可用：%s。\n扫码登录照常可用。",
                                       "Face sign-in is unavailable: %s.\nQR sign-in still works.") % why + _dev)
                return
            self.btn_face.setEnabled(False)
            self.lbl_state.setText(L("等待 Windows Hello 验证…", "Waiting for Windows Hello…"))
            self.lbl_tip.setText(L("系统会弹出验证框，用人脸（或指纹 / PIN）确认一下即可。",
                                   "Windows will show a prompt - confirm with your face (or fingerprint / PIN)."))
            self._face = {"done": False, "ok": False, "why": ""}

            def _run():
                try:
                    r, w = bio.verify("登录 AihuNode")
                except Exception as e:  # noqa: BLE001
                    r, w = False, str(e)
                self._face.update({"done": True, "ok": r, "why": w})

            threading.Thread(target=_run, daemon=True).start()
            self._face_timer.start()

        def _face_poll(self):
            f = getattr(self, "_face", None)
            if not f or not f.get("done"):
                return
            self._face_timer.stop()
            self.btn_face.setEnabled(True)
            if f.get("ok"):
                self.render()
                self.lbl_state.setText(L("✅ 已通过 Windows Hello，免扫登录",
                                         "✅ Windows Hello passed - signed in without a scan"))
                self.lbl_state.setStyleSheet(
                    "font-size:15px;font-weight:700;color:%s;" % C_OK)
                self.lbl_tip.setText(L("身份已由系统验证（人脸 / 指纹 / PIN），本次没有扫码。",
                                       "Your identity was verified by Windows (face / fingerprint / PIN); no QR scan was used."))
            else:
                self.btn_new.setEnabled(True)
                self.lbl_state.setText(L("未登录 · 请用手机扫码", "Not signed in · scan with your phone"))
                self.lbl_tip.setText(L("验证未通过：%s。可以再点一次「刷脸登录」，或直接用手机扫码。",
                                       "Verification failed: %s. Try Face sign-in again, or simply scan with your phone.")
                                     % f.get("why", ""))

        def copy_url(self):
            if not self.url:
                return
            try:
                QGuiApplication.clipboard().setText(self.url)
                self.lbl_tip.setText(L("链接已复制，可在 Pi Browser 地址栏粘贴打开。",
                                       "Link copied - paste it into the Pi Browser address bar to open."))
            except Exception:  # noqa: BLE001
                pass

        def do_logout(self):
            logout()
            try:
                auth.clear_token()          # v127：退出登录同时吊销本机设备令牌
            except Exception:  # noqa: BLE001
                pass
            self.code, self.url = "", ""
            self.lbl_code.setText("")
            self.lbl_url.setText("")
            self.lbl_qr.setText(L("二维码", "QR code"))
            self.lbl_state.setText(L("已退出登录 · 正在重新生成二维码…",
                                     "Logged out · regenerating the QR code…"))
            self.render()
            self.lbl_state.setText(L("已退出登录 · 正在重新生成二维码…",
                                    "Signed out · regenerating QR…"))
            self.start()

        def refresh(self, d=None):
            if not self.code or not self.timer.isActive():
                self.render()

    return LoginPane


# ---------------------------------------------------------------- 手机端配对状态推送
_push_lock = None
_last_push = [0.0]


def push_node(d):
    """把本机节点摘要推到 KV（n:<uid>），手机页据此显示配对电脑的节点状态。60 秒最多一次。"""
    import threading
    global _push_lock
    u = load_user()
    if not u:
        return
    now = time.time()
    if now - _last_push[0] < 60:
        return
    _last_push[0] = now
    info = {
        "host": os.environ.get("COMPUTERNAME") or "Windows",
        "local": d.get("local"),
        "peer": d.get("peer"),
        "lag": d.get("lag_blocks"),
        "port_ok": d.get("port_ok"),
        "ts": int(now),
    }

    def _run():
        try:
            kv_write("n:" + (u.get("uid") or u.get("username")), info)
        except Exception:  # noqa: BLE001
            pass

    try:
        if _push_lock is None:
            _push_lock = threading.Lock()
        with _push_lock:
            threading.Thread(target=_run, daemon=True).start()
    except Exception:  # noqa: BLE001
        pass
