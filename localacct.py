# -*- coding: utf-8 -*-
"""本机登录账号（v146）

为什么需要：Pi 官方只给"授权登录"（扫码/链接），没有"用户名+密码"的接口。
本模块提供的是**本机的门锁**：
  · 首次使用时，让使用者设一个自己的用户名 + 登录密码；
  · 密码用 pbkdf2-hmac-sha256（20 万轮 + 随机盐）算出哈希，整个文件再用
    Windows DPAPI（当前用户）加密后落盘：换一台机器、换一个 Windows 账户都解不开；
  · 明文密码不写盘、不上传、不进日志；
  · 提供校验、重设、清除；忘记密码可清除后重设，不会把程序锁死。

文件：%APPDATA%\\PiNodeGuardian\\account.dat
"""
import base64
import hashlib
import json
import os
import re
import time

import auth  # 复用其中的 DPAPI 封装

_FORMAT = 1
_ROUNDS = 200000
_NAME_RE = re.compile(r"^@?[A-Za-z0-9_.\-]{2,32}$")


def _path():
    try:
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "PiNodeGuardian")
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        return os.path.join(d, "account.dat")
    except Exception:  # noqa: BLE001
        return ""


def normalize(name):
    """统一成 @xxx 形式：允许输入 wangyang123 / @wangyang123 / 纯数字。"""
    s = (name or "").strip()
    if not s:
        return ""
    return s if s.startswith("@") else "@" + s


def check_name(name):
    """返回 (ok, 提示)。用户名允许字母、数字、下划线、点、短横，2-32 位。"""
    s = normalize(name)
    if not s:
        return False, "请填写用户名"
    if not _NAME_RE.match(s):
        return False, "用户名只能用字母、数字、_ . - ，长度 2-32 位"
    return True, ""


def check_pwd(pwd):
    if not pwd or len(pwd) < 6:
        return False, "密码至少 6 位（建议字母 + 数字混排）"
    if len(pwd) > 64:
        return False, "密码太长（最多 64 位）"
    return True, ""


def _hash(pwd, salt):
    return hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, _ROUNDS)


def save(name, pwd):
    """创建/覆盖本机账号。返回 (ok, msg)。"""
    ok, msg = check_name(name)
    if not ok:
        return False, msg
    ok, msg = check_pwd(pwd)
    if not ok:
        return False, msg
    p = _path()
    if not p:
        return False, "找不到可写目录"
    salt = os.urandom(16)
    body = {
        "d": _FORMAT,
        "u": normalize(name),
        "s": base64.b64encode(salt).decode("ascii"),
        "h": base64.b64encode(_hash(pwd, salt)).decode("ascii"),
        "rounds": _ROUNDS,
        "ts": int(time.time()),
    }
    try:
        blob = auth._dpapi(json.dumps(body, ensure_ascii=False).encode("utf-8"), protect=True)
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(blob)
        os.replace(tmp, p)
        return True, "已创建本机账号 %s" % body["u"]
    except Exception as ex:  # noqa: BLE001
        return False, "保存失败：%s" % ex


def load():
    """返回 {"user": "@xxx", "ts": ...} 或 None。解不开（换机/换账户）也返回 None。"""
    p = _path()
    if not p or not os.path.isfile(p):
        return None
    try:
        raw = auth._dpapi(open(p, "rb").read(), protect=False)
        body = json.loads(raw.decode("utf-8"))
        u = body.get("u") or ""
        if not u:
            return None
        return {"user": u, "ts": int(body.get("ts") or 0)}
    except Exception:  # noqa: BLE001
        return None


def verify(pwd):
    """校验密码是否与本机账号一致。返回 (ok, msg)。"""
    p = _path()
    if not p or not os.path.isfile(p):
        return False, "本机还没有账号"
    try:
        raw = auth._dpapi(open(p, "rb").read(), protect=False)
        body = json.loads(raw.decode("utf-8"))
        salt = base64.b64decode(body.get("s") or "")
        want = base64.b64decode(body.get("h") or "")
        rounds = int(body.get("rounds") or _ROUNDS)
        got = hashlib.pbkdf2_hmac("sha256", (pwd or "").encode("utf-8"), salt, rounds)
        return (got == want), ("密码正确" if got == want else "密码不对")
    except Exception as ex:  # noqa: BLE001
        return False, "校验失败：%s" % ex


def exists():
    return load() is not None


def clear():
    """清除本机账号（忘记密码时就靠它，不会锁死程序）。"""
    p = _path()
    try:
        if p and os.path.isfile(p):
            os.remove(p)
        return True, "已清除本机账号，下次启动会重新设置"
    except Exception as ex:  # noqa: BLE001
        return False, "清除失败：%s" % ex


def display():
    """给界面显示用：@用户名；没有则空串。"""
    d = load()
    return (d or {}).get("user", "")


# ---------------- 界面（v146）：新手三步走，安全说明折叠可看
def account_dialog(parent=None, first_run=True):
    """打开"本机登录账号"窗口。返回 True 表示已建立/修改成功。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                                   QMessageBox, QPushButton, QVBoxLayout)

    dlg = QDialog(parent)
    dlg.setWindowTitle("第一次使用 · 给自己设一个登录账号" if first_run else "本机登录账号")
    dlg.setMinimumWidth(560)
    v = QVBoxLayout(dlg)
    v.setContentsMargins(22, 20, 22, 16)
    v.setSpacing(10)

    cur = display()
    head = QLabel("给这台电脑设一个属于你自己的登录账号（只做一次）" if first_run
                  else "本机当前账号：%s" % (cur or "还没有"))
    head.setStyleSheet("font-size:15px;font-weight:800;color:#ffd479;")
    head.setWordWrap(True)
    v.addWidget(head)

    tip = QLabel("① 用户名填你 Pi 里的 @用户名（去掉 @ 也行）　② 设一个 6 位以上的密码　"
                 "③ 点“创建并进入”")
    tip.setWordWrap(True)
    tip.setStyleSheet("font-size:12.5px;color:#b9b0d6;")
    v.addWidget(tip)

    r1 = QHBoxLayout()
    r1.addWidget(QLabel("用户名："))
    ed_u = QLineEdit(cur.lstrip("@") if cur else "")
    ed_u.setPlaceholderText("例如 wangshengyang 或 31415926")
    r1.addWidget(ed_u, 1)
    v.addLayout(r1)

    r2 = QHBoxLayout()
    r2.addWidget(QLabel("密码："))
    ed_p = QLineEdit()
    ed_p.setEchoMode(QLineEdit.Password)
    ed_p.setPlaceholderText("至少 6 位，建议字母 + 数字")
    r2.addWidget(ed_p, 1)
    v.addLayout(r2)

    r3 = QHBoxLayout()
    r3.addWidget(QLabel("再输一遍："))
    ed_p2 = QLineEdit()
    ed_p2.setEchoMode(QLineEdit.Password)
    r3.addWidget(ed_p2, 1)
    v.addLayout(r3)

    msg = QLabel("")
    msg.setWordWrap(True)
    msg.setStyleSheet("font-size:12px;color:#ff9a9a;")
    v.addWidget(msg)

    btn_why = QPushButton("这是什么？为什么安全？（点开看）")
    btn_why.setFlat(True)
    btn_why.setCursor(Qt.PointingHandCursor)
    btn_why.setStyleSheet("color:#8fd4ff;text-align:left;font-size:12.5px;")
    v.addWidget(btn_why, 0, Qt.AlignLeft)

    why = QLabel(
        "这是这台电脑自己的“门锁”，不是 Pi 账号密码 —— Pi 官方没有“用户名+密码”登录接口，"
        "Pi 身份只能靠官方授权（扫码或登录链接）。\n\n"
        "密码怎么存：先算成不可逆的哈希（PBKDF2-SHA256，20 万轮 + 随机盐），再把整份记录用 "
        "Windows 自带的 DPAPI 按“当前 Windows 账户”加密。结果是：\n"
        "· 文件被拷到别的电脑 → 解不开；\n"
        "· 同一台电脑换一个 Windows 用户 → 也解不开；\n"
        "· 直接用记事本打开那个文件 → 只有乱码；\n"
        "· 程序本身不保存明文密码，不上传，不写日志。\n\n"
        "用户名只是“这是谁”的标签，方便和你 Pi 账号对上号，它本身不能当密码用"
        "（否则知道 @ 名字就能接管别人的节点）。\n\n"
        "忘了密码：点“重置本机账号”，清掉后重新设一次即可，不会把程序锁死。")
    why.setWordWrap(True)
    why.setStyleSheet("font-size:12.5px;color:#d9d4ea;background:#241a3f;"
                      "border:1px solid #4a3373;border-radius:8px;padding:12px;")
    why.hide()
    v.addWidget(why)

    def _toggle():
        show = not why.isVisible()
        why.setVisible(show)
        btn_why.setText("看不懂？点这里收起来" if show else "这是什么？为什么安全？（点开看）")

    btn_why.clicked.connect(_toggle)

    row = QHBoxLayout()
    row.addStretch(1)
    b_ok = QPushButton("创建并进入" if first_run else "保存修改")
    b_ok.setMinimumHeight(36)
    b_ok.setStyleSheet("QPushButton{background:#2b3a2f;color:#d8ffe0;border:1px solid #3f6b4a;"
                       "border-radius:8px;padding:0 20px;font-weight:800;}"
                       "QPushButton:hover{background:#356045;}")
    b_reset = QPushButton("重置本机账号")
    b_reset.setMinimumHeight(36)
    b_reset.setStyleSheet("QPushButton{background:#3a2a1f;color:#ffd9b8;border:1px solid #6b4a30;"
                          "border-radius:8px;padding:0 14px;}")
    b_skip = QPushButton("先跳过")
    b_skip.setMinimumHeight(36)
    b_skip.setStyleSheet("QPushButton{background:#241a3f;color:#cfc7e6;border:1px solid #4a3373;"
                         "border-radius:8px;padding:0 16px;}")
    row.addWidget(b_ok)
    if not first_run:
        row.addWidget(b_reset)
    row.addWidget(b_skip)
    v.addLayout(row)

    def _save():
        ok, m = check_name(ed_u.text())
        if not ok:
            msg.setText(m)
            return
        if ed_p.text() != ed_p2.text():
            msg.setText("两次输入的密码不一致")
            return
        ok, m = check_pwd(ed_p.text())
        if not ok:
            msg.setText(m)
            return
        ok, m = save(ed_u.text(), ed_p.text())
        if not ok:
            msg.setText(m)
            return
        QMessageBox.information(
            dlg, "已创建",
            "好了 ✅\n\n本机账号：%s\n以后打开程序直接进，不用再输。\n\n"
            "（这份记录用 Windows 账户加密，只在这台电脑、这个 Windows 用户名下有效）"
            % normalize(ed_u.text()))
        dlg.done(1)

    def _reset():
        if QMessageBox.question(
                dlg, "确认重置",
                "会清掉本机记住的账号与密码（不影响 Pi 账号，也不影响节点运行）。\n继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        ok, m = clear()
        QMessageBox.information(dlg, "已重置", m)
        dlg.done(1)

    b_ok.clicked.connect(_save)
    b_reset.clicked.connect(_reset)
    b_skip.clicked.connect(lambda: dlg.done(0))
    dlg.exec()
    return dlg.result() == 1
