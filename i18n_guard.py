# -*- coding: utf-8 -*-
"""i18n_guard —— 英文模式的动态文本兜底（V1.66.9.9）

界面里有一部分文案是运行时用 setText / set_stat / 日志回填生成的，
窗口建完之后再遍历一遍（localize）也覆盖不到，于是出现"同一页里
英文界面夹一串中文"。这个模块的做法是：英文模式下每 250ms 扫一遍
可见控件，凡是文本整体是中文、且能在词表里查到对应英文的，就地换掉；
查不到的记进 en_gaps.txt，方便继续补词条。

只做"整体替换"，不动含 HTML 的富文本、也不动超过 300 字的长文，
避免把协议正文、富文本排版改坏。
"""
import os
import re

ZH = re.compile(r"[\u4e00-\u9fff]")

_TABLE = {}
_TPL = []
_GAPS = {}
_LOG = None
_installed = False


def _build_tpl():
    """把带 %s/%d/%f 的词条编译成正则模板，供"已过期 3 天"这类动态串使用。"""
    _TPL.clear()
    for k, v in _TABLE.items():
        if "%" not in k or "%" not in v:
            continue
        segs = re.split(r"(%[sdf])", k)
        parts = []
        n = 0
        for s in segs:
            if re.fullmatch(r"%[sdf]", s or ""):
                parts.append(r"(-?\d+(?:\.\d+)?|.+?)")
                n += 1
            elif s:
                parts.append(re.escape(s))
        if not n:
            continue
        try:
            _TPL.append((re.compile("^" + "".join(parts) + "$"), v, n))
        except Exception:  # noqa: BLE001
            continue


def set_table(table, log_path=None):
    """table: {中文原文: 英文}；log_path: 未译清单落地路径。"""
    global _TABLE, _LOG
    try:
        _TABLE = dict(table or {})
    except Exception:  # noqa: BLE001
        _TABLE = {}
    _LOG = log_path
    _build_tpl()


def _fallback(s):
    """词表里没有时，交给 core.en_text 兜底（整句/短语表 + 单位/标点归一，
    保证英文页不出现中文；仍译不出的残片会被 core 记进 en_report_gaps.txt）。

    V1.66.12：长文（>160 字）不再走这条兜底——core.en_text 对整段中文只会
    逐词抠掉汉字，剩下的全是标点，反而把正文弄成“乱码英文”。长文必须靠
    词表整段命中（板块正文已在 main.EN_DICT 里程序化注入）。
    """
    if not s or len(s) > 160:
        return None
    try:
        import core
        v = core.en_text(s)
        if v and not ZH.search(v):
            return v
    except Exception:  # noqa: BLE001
        pass
    return None


def _look(s):
    """查词表：先原样，再去掉 & 快捷键标记、去空白前后；最后试动态模板。"""
    if not s:
        return None
    for k in (s, s.replace("&", ""), s.strip()):
        v = _TABLE.get(k)
        if v:
            return v
    for rx, v, n in _TPL:
        m = rx.match(s.strip())
        if not m:
            continue
        out = v
        for g in m.groups():
            out = re.sub(r"%[sdf]", g.replace("\\", "\\\\"), out, count=1)
        return out
    v = _fallback(s)
    if v:
        _gap(s)          # 词表没收录，先记一笔，便于后续补成正式词条
    return v


def _known(s):
    """V1.66.12：整段命中词表（含「· 」前缀变体）的长文本也算"已译"。
    板块卡正文一行常有 60~200 字，超过扫描的长度上限但仍应替换。"""
    if not s:
        return False
    t = s.strip()
    for k in (t, t.replace("&", "")):
        v = _TABLE.get(k)
        if v:
            return True
    return False



def _gap(s):
    if s in _GAPS:
        return
    _GAPS[s] = 1
    if not _LOG:
        return
    try:
        d = os.path.dirname(_LOG)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(s.replace("\n", "\\n") + "\n")
    except Exception:  # noqa: BLE001
        pass


def sweep_once():
    """扫一遍所有可见控件，把漏译的中文换成英文。"""
    try:
        import i18n
        if not i18n.is_en():
            return 0
        from PySide6.QtWidgets import (
            QApplication, QLabel, QPushButton, QCheckBox, QRadioButton,
            QToolButton, QGroupBox, QTabWidget, QComboBox, QLineEdit,
        )
    except Exception:  # noqa: BLE001
        return 0
    fixed = 0
    for w in QApplication.allWidgets():
        try:
            if not w.isVisible():
                continue
            # 窗口标题
            try:
                t = w.windowTitle()
                if t and len(t) < 60 and ZH.search(t):
                    nv = _look(t)
                    if nv and nv != t:
                        w.setWindowTitle(nv)
                        fixed += 1
                    elif not nv:
                        _gap(t)
            except Exception:  # noqa: BLE001
                pass
            if isinstance(w, (QLabel, QPushButton, QCheckBox, QRadioButton,
                              QToolButton, QGroupBox)):
                t = w.text() if not isinstance(w, QGroupBox) else w.title()
                if t and (len(t) < 300 or _known(t)) and "<" not in t and ZH.search(t):
                    nv = _look(t)
                    if nv and nv != t:
                        try:
                            if isinstance(w, QGroupBox):
                                w.setTitle(nv)
                            else:
                                w.setText(nv)
                            fixed += 1
                        except Exception:  # noqa: BLE001
                            pass
                    elif not nv:
                        _gap(t)
            elif isinstance(w, QComboBox):
                for i in range(w.count()):
                    t = w.itemText(i)
                    if t and ZH.search(t):
                        nv = _look(t)
                        if nv and nv != t:
                            try:
                                w.setItemText(i, nv)
                                fixed += 1
                            except Exception:  # noqa: BLE001
                                pass
                        elif not nv:
                            _gap(t)
            elif isinstance(w, QLineEdit):
                t = w.placeholderText()
                if t and ZH.search(t):
                    nv = _look(t)
                    if nv and nv != t:
                        try:
                            w.setPlaceholderText(nv)
                            fixed += 1
                        except Exception:  # noqa: BLE001
                            pass
                    elif not nv:
                        _gap(t)
            elif isinstance(w, QTabWidget):
                for i in range(w.count()):
                    t = w.tabText(i)
                    if t and ZH.search(t):
                        nv = _look(t)
                        if nv and nv != t:
                            try:
                                w.setTabText(i, nv)
                                fixed += 1
                            except Exception:  # noqa: BLE001
                                pass
                        elif not nv:
                            _gap(t)
            # 悬停提示
            try:
                tip = w.toolTip()
                if tip and len(tip) < 300 and "<" not in tip and ZH.search(tip):
                    nv = _look(tip)
                    if nv and nv != tip:
                        w.setToolTip(nv)
                        fixed += 1
                    elif not nv:
                        _gap(tip)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            continue
    return fixed


def install(app, interval=250):
    global _installed
    if _installed:
        return
    try:
        from PySide6.QtCore import QTimer
        timer = QTimer(app)
        timer.setInterval(interval)
        timer.timeout.connect(sweep_once)
        timer.start()
        app._i18n_guard_timer = timer
        _installed = True
    except Exception:  # noqa: BLE001
        pass
