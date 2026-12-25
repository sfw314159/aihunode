# -*- coding: utf-8 -*-
"""v127：设备令牌（标准做法）——一次扫码，之后自动登录。

三条原则（标准化，不自己造协议）：
  1. 身份来源统一为「扫码授权」：现有 Pi 账号扫码 / 将来的微信扫码，都只负责
     把 用户ID 交给本模块，模块不关心扫码来自谁；
  2. 本地只保存一枚设备令牌，用 Windows DPAPI（CryptProtectData）加密，
     只有当前 Windows 用户能解开，不落明文、不上传；
  3. IP 只作为审计字段记录，绝不作为「是不是同一个人」的判定依据
     （家宽动态 IP、运营商 NAT 都会误判）；IP 变了只提示，不拦截。

文件：
  %APPDATA%\\PiNodeGuardian\\device.json    {uid, provider, machine, ip, ips[], ts}
  %APPDATA%\\PiNodeGuardian\\device.token   DPAPI 加密的令牌
"""

import base64
import ctypes
import hashlib
import json
import os
import secrets
import time
import urllib.request
from ctypes import wintypes

_TOKEN_TTL = 30 * 24 * 3600          # 令牌 30 天，过期需重新扫码


# ---------------------------------------------------------------- 路径
def _dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "PiNodeGuardian")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return d


def _p(name):
    return os.path.join(_dir(), name)


# ---------------------------------------------------------------- 机器标识
def machine_id():
    """Windows 机器唯一标识：注册表 MachineGuid 的哈希（稳定、不含隐私）。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Cryptography") as k:
            guid, _ = winreg.QueryValueEx(k, "MachineGuid")
        return hashlib.sha256(str(guid).encode("utf-8")).hexdigest()[:16]
    except Exception:  # noqa: BLE001
        return hashlib.sha256(os.environ.get("COMPUTERNAME", "PC").encode()).hexdigest()[:16]


# ---------------------------------------------------------------- DPAPI
class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, protect=True):
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    bin_ = _BLOB(len(data), ctypes.cast(ctypes.c_char_p(data), ctypes.POINTER(ctypes.c_char)))
    bout = _BLOB()
    ok = fn(ctypes.byref(bin_), None, None, None, None, 0, ctypes.byref(bout))
    if not ok:
        raise OSError("DPAPI 调用失败")
    try:
        return ctypes.string_at(bout.pbData, bout.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(bout.pbData)


# ---------------------------------------------------------------- 令牌
def issue_token(uid):
    tok = secrets.token_urlsafe(32) + "|" + str(uid) + "|" + str(int(time.time()))
    try:
        with open(_p("device.token"), "wb") as f:
            f.write(_dpapi(tok.encode("utf-8")))
        return True
    except Exception:  # noqa: BLE001
        return False


def read_token():
    """返回 (uid, 签发时间)；失败返回 (None, 0)。"""
    try:
        raw = _dpapi(open(_p("device.token"), "rb").read(), protect=False).decode("utf-8")
        parts = raw.split("|")
        if len(parts) >= 3:
            return parts[1], int(parts[2])
    except Exception:  # noqa: BLE001
        pass
    return None, 0


def clear_token():
    try:
        os.remove(_p("device.token"))
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 绑定记录
def _read_dev():
    try:
        with open(_p("device.json"), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {}


def _write_dev(d):
    try:
        with open(_p("device.json"), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def ip_now(timeout=4.0):
    for url in ("https://v4.ipify.org", "https://api.ipify.org", "http://ifconfig.me/ip"):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                s = r.read().decode("utf-8", "ignore").strip()
            if s and len(s) <= 45:
                return s
        except Exception:  # noqa: BLE001
            continue
    return ""


def record_login(uid, provider="pi"):
    """扫码成功后调用：写绑定记录 + 发设备令牌。"""
    d = _read_dev()
    ip = ip_now()
    ips = [x for x in (d.get("ips") or []) if x]
    if ip and ip not in ips:
        ips.insert(0, ip)
    d.update({"uid": str(uid or ""), "provider": provider,
              "machine": machine_id(), "ip": ip, "ips": ips[:5],
              "ts": int(time.time())})
    _write_dev(d)
    issue_token(uid)
    return d


def state():
    """给界面用的一句话状态 + 明细。"""
    d = _read_dev()
    uid, ts = read_token()
    # v141：30 天令牌滚动续期——只要本机还在用、还是同一台机器，就自动顺延，
    # 用户不会遇到「用着用着突然要重扫」。
    if uid and ts and d.get("uid") and str(d.get("uid")) == str(uid):
        if time.time() - ts > 20 * 24 * 3600:
            if issue_token(uid):
                ts = int(time.time())
    expired = (not ts) or (time.time() - ts > _TOKEN_TTL)
    bound = bool(d.get("uid")) and bool(uid) and str(d.get("uid")) == str(uid)
    same_machine = d.get("machine") == machine_id()
    ip = ip_now()
    ip_seen = ip and ip in (d.get("ips") or [])
    if bound and same_machine and not expired:
        level, text = "ok", "已登录 · 本机免扫（令牌有效，还剩 %d 天）" % max(
            0, int((_TOKEN_TTL - (time.time() - ts)) / 86400))
    elif bound and not same_machine:
        level, text = "warn", "已登录 · 换了一台电脑，建议重新扫码绑定"
    elif bound and expired:
        level, text = "warn", "令牌已过期（30 天），请重新扫码"
    else:
        level, text = "none", "未登录 · 请扫码"
    return {"level": level, "text": text, "ip": ip,
            "last_ip": (d.get("ips") or [""])[0], "ip_seen": ip_seen,
            "uid": d.get("uid") or "", "provider": d.get("provider") or "",
            "machine": d.get("machine") or "", "ts": d.get("ts") or 0}


# ---------------------------------------------------------------- 微信（标准 OAuth2）
WX_QR = ("https://open.weixin.qq.com/connect/qrconnect?appid=%s&redirect_uri=%s"
         "&response_type=code&scope=snsapi_login&state=%s#wechat_redirect")


def wx_auth_url(appid, redirect_uri, state_code):
    """微信开放平台「网站应用」扫码登录地址（标准授权码流程，需企业主体）。"""
    from urllib.parse import quote
    return WX_QR % (appid, quote(redirect_uri, safe=""), state_code)


def wx_configured():
    return bool(os.environ.get("PINGUARD_WX_APPID") and os.environ.get("PINGUARD_WX_REDIRECT"))
