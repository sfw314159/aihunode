# -*- coding: utf-8 -*-
"""设置文件到底放哪 —— 只此一处说了算（V1.66.6 通用版）。

规则：
1. 主位置一律在用户自己的 %APPDATA%\\AihuNode\\settings.json；
2. 老版把设置写在 exe 同目录，第一次跑新版时复制一份过来（不删原件）；
3. 装在 C:/Program Files 这类不可写目录时，第 1 条依然成立。

main.py / core.py / ai.py 都从这里取路径，避免"一处存、另一处读"的割裂。
"""

import json
import os
import shutil
import sys

DIR_NAME = "AihuNode"
FILE_NAME = "settings.json"


def cfg_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, DIR_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return d


def config_path():
    return os.path.join(cfg_dir(), FILE_NAME)


def legacy_path():
    """老版位置：exe（或脚本）所在目录。"""
    try:
        return os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), FILE_NAME)
    except Exception:  # noqa: BLE001
        return ""


def migrate():
    """老位置有、新位置没有 —— 复制一份过来。只复制，不删除原件。"""
    try:
        old = legacy_path()
        new = config_path()
        if old and os.path.exists(old) and not os.path.exists(new):
            shutil.copy2(old, new)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def read():
    """读成 dict；读不到就给空 dict。

    V1.66.83：老位置（exe 同目录）settings.json 里的 ai_base / ai_model
    是早期「AI 模型设置」窗口写偏位置留下的。主配置里缺这两项时一并带进来，
    保证「在设置窗口里存过的接口地址和模型名」不会因为位置不同而读不到（只补这两项）。
    """
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            c = json.load(f) or {}
    except Exception:  # noqa: BLE001
        c = {}
    try:
        old = legacy_path()
        if old and os.path.exists(old):
            with open(old, "r", encoding="utf-8") as f:
                o = json.load(f) or {}
            for k in ("ai_base", "ai_model"):
                if not str(c.get(k) or "").strip() and str(o.get(k) or "").strip():
                    c[k] = o[k]
    except Exception:  # noqa: BLE001
        pass
    return c
