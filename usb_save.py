# -*- coding: utf-8 -*-
r"""usb_save.py —— 把当前源码随时存一份到 U 盘（AihuNode 存档）

用法：
    python usb_save.py          手动存一次（有变化才存，没变化跳过）
    python usb_save.py --force  不管有没有变化都存

规则：
    1. 先找 U 盘：优先 E:，其次扫可移动盘；没有 U 盘就退出（不报错、不假装成功）
    2. 存到  <U盘>\AihuNode存档\01_源码\PiNodeDev_v<版本>_<时间戳>.zip
    3. 同时把 CHANGELOG.md 复制到 <U盘>\AihuNode存档\04_文档\
    4. 追加一行到 <U盘>\AihuNode存档\备份记录.md
    5. 只保留最近 30 个源码快照，旧的自动删
    6. --auto（定时任务用）时，内容没变（按哈希判断）就跳过，避免重复堆积
"""
import hashlib
import json
import os
import re
import shutil
import sys
import time
import zipfile

SRC = os.path.dirname(os.path.abspath(__file__))
ARCH = "AihuNode存档"
SRC_DIR = "01_源码"
DOC_DIR = "04_文档"
STATE = ".last_snapshot.json"
KEEP = 30

FILES = [
    "main.py", "ui_v137.py", "culture.py", "culture_en.py", "i18n.py",
    "standard.py", "manual.py", "manual_en.py", "acctinfo.py", "core.py",
    "compliance.py", "uptime.py", "stats.py", "powerguard.py", "health_check.py",
    "login_scan.py", "localacct.py", "build_release.py", "usb_save.py",
    "version.txt", "CHANGELOG.md", "PiNodeGuardian.spec",
    "README.txt", "README_使用说明.txt", "工作总结_2026-12-07.md", "明天实测清单_20261208.md", "待办_手机遥控通道.md",
]


def log(msg):
    print("[usb_save] %s" % msg, flush=True)


def _is_removable(root):
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)) == 2
    except Exception:  # noqa: BLE001
        return False


def find_usb():
    """返回可用的 U 盘根目录：优先 E:，然后任意可移动盘；找不到返回 None。"""
    if os.path.isdir("E:\\") and _is_removable("E:\\"):
        return "E:\\"
    for d in "DFGHIJKLMNOPQRSTUVWXYZ":
        root = d + ":\\"
        if os.path.isdir(root) and _is_removable(root):
            return root
    return None


def app_version():
    try:
        with open(os.path.join(SRC, "main.py"), "r", encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r'^APP_VER_PUBLIC\s*=\s*"([^"]+)"', txt, re.M)
        if m:
            return m.group(1)  # 形如 V1.66.4
    except Exception:  # noqa: BLE001
        pass
    return "unknown"


def fingerprint():
    """main.py + ui_v137.py + CHANGELOG.md 的哈希，用来判断“有没有新改动”。"""
    h = hashlib.sha256()
    for n in ("main.py", "ui_v137.py", "CHANGELOG.md", "version.txt"):
        p = os.path.join(SRC, n)
        if os.path.exists(p):
            h.update(n.encode())
            with open(p, "rb") as f:
                h.update(f.read())
    return h.hexdigest()


def usb_root_or_none():
    root = find_usb()
    if not root:
        log("没找到 U 盘，跳过（不生成任何文件）")
        return None
    return root


def save(force=False):
    root = usb_root_or_none()
    if not root:
        return 2
    arc = os.path.join(root, ARCH)
    src_dir = os.path.join(arc, SRC_DIR)
    doc_dir = os.path.join(arc, DOC_DIR)
    os.makedirs(src_dir, exist_ok=True)
    os.makedirs(doc_dir, exist_ok=True)

    fp = fingerprint()
    st_path = os.path.join(src_dir, STATE)
    if not force and os.path.exists(st_path):
        try:
            with open(st_path, "r", encoding="utf-8") as f:
                old = json.load(f)
            if old.get("fingerprint") == fp:
                log("内容没变，跳过（上次快照 %s）" % old.get("zip", ""))
                return 0
        except Exception:  # noqa: BLE001
            pass

    ver = app_version()
    ts = time.strftime("%Y%m%d_%H%M")
    name = "PiNodeDev_v%s_%s.zip" % (ver.replace("V", "").replace(".", ""), ts)
    target = os.path.join(src_dir, name)
    if os.path.exists(target):  # 同一分钟内又存一次：加秒，避免互相覆盖
        ts2 = time.strftime("%Y%m%d_%H%M%S")
        name = "PiNodeDev_v%s_%s.zip" % (ver.replace("V", "").replace(".", ""), ts2)
        target = os.path.join(src_dir, name)

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for n in FILES:
            p = os.path.join(SRC, n)
            if os.path.isfile(p):
                z.write(p, n)
        # 其它 .py 一并收进去（除临时补丁脚本 _patch_*.py）
        for n in sorted(os.listdir(SRC)):
            if n.endswith(".py") and n not in FILES and not n.startswith("_") \
                    and not n.startswith("patch"):
                z.write(os.path.join(SRC, n), n)
    log("已存：%s（%.1f KB）" % (target, os.path.getsize(target) / 1024.0))

    # CHANGELOG 单份留档，方便不开 zip 直接看
    ch = os.path.join(SRC, "CHANGELOG.md")
    if os.path.exists(ch):
        shutil.copy2(ch, os.path.join(doc_dir, "CHANGELOG_%s.md" % time.strftime("%Y%m%d")))

    # 备份记录
    rec = os.path.join(arc, "备份记录.md")
    new_file = not os.path.exists(rec)
    with open(rec, "a", encoding="utf-8") as f:
        if new_file:
            f.write("# AihuNode 存档备份记录\n\n| 时间 | 版本 | 文件 | 大小 |\n|---|---|---|---|\n")
        f.write("| %s | %s | %s | %.0f KB |\n"
                % (time.strftime("%Y-%m-%d %H:%M"), ver,
                   name, os.path.getsize(target) / 1024.0))

    # 记住这次指纹
    try:
        with open(st_path, "w", encoding="utf-8") as f:
            json.dump({"fingerprint": fp, "zip": name,
                       "ts": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass

    # 清理旧快照
    zips = sorted([x for x in os.listdir(src_dir) if x.endswith(".zip")])
    for old in zips[:-KEEP]:
        try:
            os.remove(os.path.join(src_dir, old))
            log("清掉旧快照 %s" % old)
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(save(force="--force" in sys.argv))
