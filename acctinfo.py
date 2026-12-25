# -*- coding: utf-8 -*-
"""v160 账户信息（本机模块）

三样东西，全部只在本机读取 / 保存 / 显示，不上传：
  1. 用户名        —— 自动读取。优先 Pi Desktop 的 user-preferences.json 里的
                      registeredUsername；读不到再用扫码登录模块记住的用户名。
  2. 主网清单状态  —— Pi 官方没有公开的只读接口，程序不代查、不猜。
                      由使用者在面板里选一次：8绿9黄 / 9绿。
  3. Node Bonus    —— 同上，由使用者把挖矿页上的数值填一次（π/hr）。

边界（与"绿色通用版"一致）：
  * 只读 Pi Desktop 的那一个用户名字段，绝不读、不落盘助记词 / 私钥（stellarSecretSeed）。
  * 本机文件只存显示用的三项 + 登记时间，不含口令、令牌、钱包地址。
  * 不进入 push_node 上报，不写云端、不写飞书。

文件：%APPDATA%\\PiNodeGuardian\\acct_local.json
"""
import json
import os
import time

CHECKLIST_8G9Y = "8g9y"
CHECKLIST_9G = "9g"

CHECKLIST_LABELS = {
    CHECKLIST_8G9Y: "8 绿 9 黄",
    CHECKLIST_9G: "9 绿",
}

CHECKLIST_FULL = {
    CHECKLIST_8G9Y: "前八项绿、第九项黄（等第九项）",
    CHECKLIST_9G: "九项全绿（已完成迁移准备）",
}


# ---------------- 路径 ----------------
def _cfg_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "PiNodeGuardian")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return d


def local_file():
    return os.path.join(_cfg_dir(), "acct_local.json")


# ---------------- 用户名（自动） ----------------
def pi_desktop_pref_path():
    base = os.environ.get("APPDATA") or ""
    return os.path.join(base, "Pi Network", "user-preferences.json") if base else ""


def pi_desktop_username():
    """只取 registeredUsername 一个字段；助记词等一概不碰。"""
    p = pi_desktop_pref_path()
    if not p or not os.path.isfile(p):
        return ""
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        u = (d.get("registeredUsername") or "").strip()
        return u
    except Exception:  # noqa: BLE001
        return ""


def login_username():
    try:
        u = _login_user()
        if isinstance(u, dict):
            return (u.get("username") or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _login_user():
    import login_scan          # 延迟导入：独立测试本模块时不牵连 Qt
    return login_scan.load_user()


def detect_username():
    """返回 (用户名, 来源)。来源：pi_desktop / login / ''。"""
    u = pi_desktop_username()
    if u:
        return u, "pi_desktop"
    u = login_username()
    if u:
        return u, "login"
    return "", ""


# ---------------- 本机记录 ----------------
def load():
    try:
        with open(local_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {}


def save(username=None, checklist=None, bonus=None):
    """只写显示用的三项 + 时间；任何一项传 None 表示不改。返回保存后的记录。"""
    d = load()
    if username is not None:
        d["username"] = str(username).strip()
    if checklist is not None:
        d["checklist"] = checklist if checklist in CHECKLIST_LABELS else ""
    if bonus is not None:
        d["bonus"] = str(bonus).strip()
    d["ts"] = int(time.time())
    try:
        with open(local_file(), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        pass
    return d


def clear():
    try:
        os.remove(local_file())
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------- Pi 官方数值（每日自动采集 · V1.66.79） ----------------
def pi_metrics_file():
    base = os.environ.get("APPDATA") or ""
    return os.path.join(base, "AihuNode", "pi_metrics.json") if base else ""


def pi_metrics(max_age_h=36):
    """读 pi_daily.ps1 每天写一次的 Pi 官方页面数值（节点奖励 / 挖矿率）。

    只认 status=ok 的记录；超过 max_age_h 小时视为过期——官方页面自己写着
    「調整正在進行中，此值可能會發生變化」，把旧数照显会误导。
    读不到一律返回 {}，绝不编数。
    """
    p = pi_metrics_file()
    if not p or not os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or d.get("status") != "ok":
            return {}
        t = time.strptime(str(d.get("fetched_at") or ""), "%Y-%m-%d %H:%M:%S")
        age = (time.time() - time.mktime(t)) / 3600.0
        d["age_h"] = round(age, 2)
        d["stale"] = bool(max_age_h and age > max_age_h)
        return d
    except Exception:  # noqa: BLE001
        return {}


# ---------------- 给界面用 ----------------
def fmt_bonus(v):
    """0.26 / 0.26 π/hr —— 只做展示格式化，不做任何推算。"""
    s = (v or "").strip()
    if not s:
        return ""
    try:
        n = float(s)
        return ("%.4f" % n).rstrip("0").rstrip(".")
    except Exception:  # noqa: BLE001
        return s


def summary():
    """给卡片/窗口的只读视图。缺的项一律留空，不编数。"""
    d = load()
    user_auto, src = detect_username()
    user = user_auto or (d.get("username") or "")
    chk = d.get("checklist") or ""
    bonus = d.get("bonus") or ""
    ts = int(d.get("ts") or 0)
    m = pi_metrics()
    return {
        "username": user,
        "username_auto": user_auto,
        "username_src": src,
        "checklist": chk,
        "checklist_label": CHECKLIST_LABELS.get(chk, ""),
        "checklist_full": CHECKLIST_FULL.get(chk, ""),
        "bonus": fmt_bonus(bonus),
        # V1.66.79：Pi 官方页面每日自动读到的两项（展示用，不参与任何评分）
        "node_bonus_auto": fmt_bonus(str(m.get("node_bonus") or "")) if m else "",
        "rate_auto": fmt_bonus(str(m.get("total_rate") or "")) if m else "",
        "app_version_auto": str(m.get("app_version") or "") if m else "",
        "metrics_at": str(m.get("fetched_at") or "") if m else "",
        "metrics_stale": bool(m.get("stale")) if m else False,
        "ts": ts,
        "ts_text": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "",
        "local_file": local_file(),
    }
