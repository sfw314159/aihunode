# -*- coding: utf-8 -*-
"""本机登录口令（localgate）—— v146

设计边界（务必记住）：
  · 这是「本机的门锁」，不是 Pi 账号密码。Pi 身份仍然只由官方授权产生。
  · 用户名用 Pi 里的 @用户名，只做「这是谁」的标记与核对，不承担验证作用。
  · 口令不存明文：PBKDF2-HMAC-SHA256 加盐派生，再整份用 Windows DPAPI 加密落盘
    （CryptProtectData）。文件被拷到别的电脑、或者被同一台电脑的另一个 Windows
    账户打开，都解不开 —— 这是它"安全"的全部来源。
  · 设一次，平时开机直接进；忘记口令可「重置」（清掉本机记录，重新设一次）。

落盘：%APPDATA%\\PiNodeGuardian\\local.cred
"""
import base64
import hashlib
import json
import os
import re
import secrets
import time

import auth   # 复用 auth._dpapi / auth._dir / auth.machine_id

FILE = "local.cred"
ITERS = 260000
USER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,27}$")


def _path():
    try:
        return os.path.join(auth._dir(), FILE)
    except Exception:  # noqa: BLE001
        return FILE


def norm_user(u):
    """去掉开头的 @、空白；保留大小写（Pi 用户名大小写固定）。"""
    return (u or "").strip().lstrip("@").strip()


def valid_user(u):
    return bool(USER_RE.match(norm_user(u)))


def _derive(pwd, salt, iters):
    return hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, iters)


# ------------------------------------------------------------------ 读写
def _load():
    p = _path()
    if not os.path.exists(p):
        return None
    try:
        raw = auth._dpapi(open(p, "rb").read(), protect=False)
        d = json.loads(raw.decode("utf-8"))
        if isinstance(d, dict) and d.get("user"):
            return d
    except Exception:  # noqa: BLE001
        return None
    return None


def exists():
    return _load() is not None


def info():
    d = _load()
    if not d:
        return {"exists": False}
    return {
        "exists": True,
        "user": d.get("user", ""),
        "created": d.get("created", 0),
        "machine": d.get("machine", ""),
        "same_machine": d.get("machine", "") == auth.machine_id(),
    }


def create(user, pwd):
    """首次设置 / 修改：写一份新的本机凭据。返回 (ok, msg)。"""
    u = norm_user(user)
    if not valid_user(u):
        return False, "用户名只能用字母、数字、下划线、点、横线，1-28 位（不要带 @）"
    if len(pwd or "") < 6:
        return False, "口令至少 6 位"
    salt = secrets.token_bytes(16)
    h = _derive(pwd, salt, ITERS)
    d = {
        "v": 1,
        "user": u,
        "algo": "pbkdf2-hmac-sha256",
        "iters": ITERS,
        "salt": base64.b64encode(salt).decode(),
        "hash": base64.b64encode(h).decode(),
        "machine": auth.machine_id(),
        "created": int(time.time()),
    }
    try:
        blob = auth._dpapi(json.dumps(d, ensure_ascii=False).encode("utf-8"), protect=True)
        p = _path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(blob)
        try:
            os.chmod(p, 0o600)
        except Exception:  # noqa: BLE001
            pass
        return True, "已保存"
    except Exception as ex:  # noqa: BLE001
        return False, "保存失败：%s" % ex


def verify(user, pwd):
    d = _load()
    if not d:
        return False, "本机还没有设置口令"
    if norm_user(user) != d.get("user"):
        return False, "用户名对不上"
    try:
        salt = base64.b64decode(d.get("salt", ""))
        want = base64.b64decode(d.get("hash", ""))
        got = _derive(pwd or "", salt, int(d.get("iters") or ITERS))
        if secrets.compare_digest(got, want):
            return True, "口令正确"
    except Exception:  # noqa: BLE001
        return False, "校验失败"
    return False, "口令不对"


def reset():
    try:
        os.remove(_path())
        return True
    except FileNotFoundError:
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ 界面
HELP_TEXT = (
    "【这是什么】\n"
    "一个只在你这台电脑上生效的“开机口令”，作用像保险箱的锁：证明坐在这台电脑前的是你本人。\n\n"
    "【为什么安全：Windows 账户加密（DPAPI）】\n"
    "Windows 自带一套数据保护机制（DPAPI）。保存口令时，系统会用你当前 Windows 账户的密钥把它加密；"
    "解密时同样只能由这个 Windows 账户完成。所以：\n"
    "  · 文件被拷到另一台电脑 → 解不开；\n"
    "  · 同一台电脑换一个 Windows 用户登录 → 也解不开；\n"
    "  · 有人直接打开那个文件 → 看到的是一堆乱码。\n"
    "程序另外还做了一层：口令本身不保存，只保存加盐后的哈希（PBKDF2-SHA256，26 万次迭代），"
    "就算有人解开了外层加密，也还原不出你输的那串口令。\n\n"
    "【用户名写什么】\n"
    "写你 Pi 里的 @用户名（去掉 @）。它只是“这是谁”的标签，用来和你 Pi 账号对上号；"
    "换个账号或换台电脑时，程序靠它提示你“这台机器上记的是别人”。\n\n"
    "【要输几次】\n"
    "只设这一次。以后打开程序直接进，不再问。\n\n"
    "【忘了怎么办】\n"
    "点“重置”：清掉本机记录，重新设一次即可，不会把程序锁死。\n\n"
    "【它不是 Pi 密码】\n"
    "Pi 官方没有“用户名+密码”登录接口。节点身份与在线率统计仍要 Pi 官方授权（扫码或登录链接），"
    "那是另一把钥匙，两者互不替代。"
)


def _q():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel,
                                   QLineEdit, QPushButton, QVBoxLayout)
    return Qt, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout


def CredDialog(parent=None, first_run=False):
    """首次设置 / 修改 / 重置 本机登录口令。返回 True 表示这次有写入或重置。"""
    Qt, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout = _q()
    dlg = QDialog(parent)
    dlg.setWindowTitle("设置本机登录口令" if first_run else "本机登录口令")
    dlg.setMinimumWidth(560)
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(22, 20, 22, 16)
    lay.setSpacing(10)

    cur = info()
    if cur.get("exists") and not first_run:
        head = QLabel("本机当前登记：@%s\n（设置于 %s）" % (
            cur.get("user", ""),
            time.strftime("%Y-%m-%d %H:%M", time.localtime(cur.get("created") or 0))))
        head.setStyleSheet("font-size:13px;color:#ffd479;")
        lay.addWidget(head)

    t = QLabel("只做一次：给这台电脑设个“自己人”的口令，以后开机直接进。")
    t.setWordWrap(True)
    t.setStyleSheet("font-size:14px;font-weight:700;color:#e9e4ff;")
    lay.addWidget(t)

    u_row = QHBoxLayout()
    u_row.addWidget(QLabel("用户名（Pi 的 @用户名，去掉 @）："))
    ed_user = QLineEdit(cur.get("user", "") if cur.get("exists") else "")
    ed_user.setPlaceholderText("例如 wangshengyang 或 314159")
    u_row.addWidget(ed_user, 1)
    lay.addLayout(u_row)

    p_row = QHBoxLayout()
    p_row.addWidget(QLabel("登录口令（至少 6 位）："))
    ed_p1 = QLineEdit()
    ed_p1.setEchoMode(QLineEdit.Password)
    p_row.addWidget(ed_p1, 1)
    lay.addLayout(p_row)

    p2_row = QHBoxLayout()
    p2_row.addWidget(QLabel("再输一遍："))
    ed_p2 = QLineEdit()
    ed_p2.setEchoMode(QLineEdit.Password)
    p2_row.addWidget(ed_p2, 1)
    lay.addLayout(p2_row)

    msg = QLabel("")
    msg.setWordWrap(True)
    msg.setStyleSheet("font-size:12px;color:#ff9a9a;")
    lay.addWidget(msg)

    btn_help = QPushButton("这是什么？为什么安全？（点开看详细解释）")
    btn_help.setFlat(True)
    btn_help.setCursor(Qt.PointingHandCursor)
    btn_help.setStyleSheet("color:#9ad8ff;text-align:left;font-size:12.5px;")
    lay.addWidget(btn_help, 0, Qt.AlignLeft)

    help_box = QLabel(HELP_TEXT)
    help_box.setWordWrap(True)
    help_box.setStyleSheet(
        "font-size:12.5px;color:#d9d4ea;background:#241a3f;border:1px solid #4a3373;"
        "border-radius:8px;padding:12px;")
    help_box.hide()
    lay.addWidget(help_box)

    row = QHBoxLayout()
    row.addStretch(1)
    b_save = QPushButton("保存")
    b_save.setMinimumHeight(34)
    b_save.setEnabled(False)
    b_save.setStyleSheet("QPushButton{background:#2b3a2f;color:#d8ffe0;border:1px solid #3f6b4a;"
                         "border-radius:7px;padding:0 18px;font-weight:700;}"
                         "QPushButton:disabled{background:#2a2438;color:#6c6480;border:1px solid #3a3350;}")
    b_reset = QPushButton("重置（清掉本机记录）")
    b_reset.setMinimumHeight(34)
    b_reset.setStyleSheet("QPushButton{background:#3a2a1f;color:#ffd9b8;border:1px solid #6b4a30;"
                          "border-radius:7px;padding:0 14px;}")
    b_skip = QPushButton("先跳过")
    b_skip.setMinimumHeight(34)
    b_skip.setStyleSheet("QPushButton{background:#241a3f;color:#cfc7e6;border:1px solid #4a3373;"
                         "border-radius:7px;padding:0 16px;}")
    row.addWidget(b_save)
    if cur.get("exists"):
        row.addWidget(b_reset)
    row.addWidget(b_skip)
    lay.addLayout(row)

    state = {"wrote": False}

    def _check(*_a):
        ok = valid_user(ed_user.text()) and len(ed_p1.text()) >= 6 and ed_p1.text() == ed_p2.text()
        b_save.setEnabled(ok)
        if ed_user.text() and not valid_user(ed_user.text()):
            msg.setText("用户名只能用字母、数字、下划线、点、横线（不带 @）")
        elif ed_p1.text() and len(ed_p1.text()) < 6:
            msg.setText("口令至少 6 位")
        elif ed_p2.text() and ed_p1.text() != ed_p2.text():
            msg.setText("两次输入的口令不一致")
        else:
            msg.setText("")

    ed_user.textChanged.connect(_check)
    ed_p1.textChanged.connect(_check)
    ed_p2.textChanged.connect(_check)

    def _toggle_help():
        help_box.setVisible(not help_box.isVisible())
        btn_help.setText("看不懂？点这里收起来" if help_box.isVisible()
                         else "这是什么？为什么安全？（点开看详细解释）")

    btn_help.clicked.connect(_toggle_help)

    def _save():
        ok, why = create(ed_user.text(), ed_p1.text())
        if not ok:
            msg.setText(why)
            return
        state["wrote"] = True
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(
            dlg, "已保存",
            "本机登录口令已设好 ✅\n\n用户名：@%s\n以后打开程序直接进，不再询问。\n\n"
            "万一忘了：在这一页点“重置”，重新设一次即可。" % norm_user(ed_user.text()))
        dlg.done(1)

    def _reset():
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(
                dlg, "确认重置",
                "会清掉本机上记的用户名和口令（不影响 Pi 账号，也不影响节点运行）。\n继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        reset()
        state["wrote"] = True
        QMessageBox.information(dlg, "已重置", "已清掉本机记录，可以重新设置。")
        dlg.done(1)

    b_save.clicked.connect(_save)
    b_reset.clicked.connect(_reset)
    b_skip.clicked.connect(lambda: dlg.done(0))
    b_skip.setDefault(True)

    dlg.exec()
    return state["wrote"]
