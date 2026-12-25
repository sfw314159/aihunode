"""AI 诊断模块（v110）
—— 把一次体检结果翻译成"人话结论 + 怎么修"，不联网也能用。

两种模式：
1) 本地规则引擎（默认）：不联网、无需 Key，按分数/端口/专网/Peer/同步逐项给结论；
2) 在线大模型（可选）：在 settings.json 里填 ai_base / ai_key / ai_model
   （任何 OpenAI 兼容的 /chat/completions 接口，例如豆包方舟、DeepSeek），
   程序会把体检结果发过去让模型写一段诊断；调用失败自动回落本地规则。
"""

import hashlib
import json
import os
import sys
import time
import traceback
import urllib.error
import urllib.request

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QTextEdit, QVBoxLayout, QWidget)

import i18n
import ai_setup


def L(zh, en):
    try:
        return en if i18n.is_en() else zh
    except Exception:  # noqa: BLE001
        return zh


C_TEXT = "#e8e2ff"
C_DIM = "#8d84a8"
C_LINE = "#3a2c63"
C_PURPLE = "#8b6bff"
C_GREEN = "#4be0a0"
C_GOLD = "#ffc247"
C_RED = "#ff6b6b"
C_BLUE = "#5ac8fa"


def _cfg():
    """读设置：通用版统一走 cfgpath；老位置只作兜底。"""
    try:
        import cfgpath as _cfgpath
        c = _cfgpath.read()
        if c:
            return c, _cfgpath.config_path()
    except Exception:  # noqa: BLE001
        pass
    for d in ([os.path.dirname(sys.executable)] if getattr(sys, "frozen", False) else []) + \
             [os.path.dirname(os.path.abspath(__file__)), os.getcwd()]:
        p = os.path.join(d, "settings.json")
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    return json.load(f), p
            except Exception:  # noqa: BLE001
                return {}, p
    return {}, ""


def ai_config():
    """V1.66.26：Key 不再从 settings.json 里读（那里按绿色版策略恒为空串），
    改从主程序本机加密记忆里取（%APPDATA%\\AihuNode\\secrets.dat，DPAPI 加密，只有本机能解）。
    这样「保存并关闭」之后重开程序、重开设置窗，Key 都还在，不用重输。"""
    c, _ = _cfg()
    key = str(c.get("ai_key") or "").strip()
    try:
        import main as _m
        key = (_m.secret("ai_key") or "").strip() or key
    except Exception:  # noqa: BLE001
        pass
    return {
        "base": str(c.get("ai_base") or "").strip(),
        "key": key,
        "model": str(c.get("ai_model") or "").strip(),
    }


# ---------------- 本地规则引擎 ----------------
def _cap_reason(d):
    """把 score_cap 统一成一句话。

    core.apply_cap() 返回的是 (分数, 原因字符串)，所以 d["score_cap"] 正常是 str；
    早期版本/别的代码路径可能给成 [(分数, 原因), ...]。两种都兼容，绝不再 unpack 崩。
    """
    cap = (d or {}).get("score_cap")
    if not cap:
        return ""
    if isinstance(cap, str):
        return cap.strip()
    try:
        parts = []
        for it in cap:
            if isinstance(it, (list, tuple)) and len(it) >= 2:
                parts.append("%s → %d 分" % (it[1], int(it[0])))
            else:
                parts.append(str(it))
        return "；".join(parts)
    except Exception:  # noqa: BLE001
        return str(cap)


def score_of(d):
    """体检总分：优先用「节点健康 详情」报告那份（d["score_report"]），没有才退回实时快分。

    V1.66.84：以前这里直接取 d["score"]（实时快分，最高 90），跟报告的 18 项加权分
    （例如 81）并列显示，就成了「AI 报平安 90/90、报告 81」自相矛盾。
    """
    d = d or {}
    v = d.get("score_report")
    if v is None:
        v = d.get("score")
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def run_id(d):
    """一次体检的**状态**指纹（v121）。

    只取「真的换了状态」的东西：通道、端口到位数、Docker/Core 是否活、
    落后块数落在哪一档、总分落在哪个 5 分档。
    刻意不取：Peer 数（8~24 来回抖）、lag_ms 原始毫秒（1000~1200 抖动）、
    精确分数 —— 否则每 5 秒指纹就变，自动重诊断会被触发成请求风暴。
    """
    d = d or {}
    lagb = d.get("lag_blocks")
    if lagb is None:
        lb = "none"
    else:
        try:
            lb = "synced" if int(lagb) <= 5 else ("catching" if int(lagb) <= 200 else "far")
        except (TypeError, ValueError):
            lb = "none"
    try:
        sc = score_of(d) // 5   # V1.66.84：指纹按报告分分档，报告没变就不触发重诊断
    except (TypeError, ValueError):
        sc = 0
    raw = "|".join((
        "T" if d.get("tunnel_ok") else "t",
        "P%d" % int(d.get("port_ok") or 0),
        "D" if d.get("docker_ok") else "d",
        "C" if d.get("core_running") else "c",
        "U" if d.get("core_unknown") else "u",
        lb,
        "s%d" % sc,
        _cap_reason(d) or "-",
    ))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:8]


def sample_ts(d):
    """体检采样时间（HH:MM:SS）。"""
    t = (d or {}).get("ts_report")
    if not t:
        t = (d or {}).get("ts")
    try:
        return time.strftime("%H:%M:%S", time.localtime(float(t)))
    except Exception:  # noqa: BLE001
        return time.strftime("%H:%M:%S")


def analyze(d):
    """返回 (等级, 分数, 结论句, [建议条目])；等级 ok/warn/bad。"""
    d = d or {}
    score = score_of(d)   # V1.66.84：与「节点健康 详情」报告同一份分数
    cap = _cap_reason(d)
    port_ok = int(d.get("port_ok") or 0)
    peer = int(d.get("peer") or 0)
    lagb = d.get("lag_blocks")
    lag = d.get("lag_ms")
    tunnel = bool(d.get("tunnel_ok"))
    docker = bool(d.get("docker_ok"))
    core_r = bool(d.get("core_running"))

    tips = []
    if score >= 80:
        lv = "ok"
    elif score >= 60:
        lv = "warn"
    else:
        lv = "bad"

    # v120：core.apply_cap 返回的是「一条封顶原因字符串」，旧代码当列表遍历，
    # 隧道一关就 ValueError 把整块结论冻住。这里只把封顶当"存在硬故障"的信号。
    if cap:
        lv = "bad"
    # 硬故障直判，不看分数
    if (not tunnel) or (not docker) or (not core_r) or peer <= 0:
        lv = "bad"

    # 1) 同步
    if lagb is None:
        tips.append(("warn", L("读不到区块高度：Core 可能没起来，或 31401 端口没通。",
                               "Block height unavailable: Core may be down or port 31401 blocked."),
                     L("先看 Docker Desktop 里 pi-consensus 容器是不是 Running；不是就重启容器。",
                       "Check that the pi-consensus container is Running in Docker Desktop; restart it if not.")))
    elif lagb <= 5:
        tips.append(("ok", L("区块已同步（落后 %d 块），这一项满分。" % lagb,
                             "Blocks synced (lag %d), full marks." % lagb), ""))
    elif lagb <= 200:
        tips.append(("warn", L("区块略微落后 %d 块，正在追赶。" % lagb,
                               "Slightly behind by %d blocks, catching up." % lagb),
                     L("不用动，等 10 分钟会自己追上。", "Nothing to do; it catches up in ~10 min.")))
    else:
        tips.append(("warn", L("区块落后 %d 块，还在同步中。" % lagb,
                               "%d blocks behind, still syncing." % lagb),
                     L("保持开机与网络不断；关掉 Pi 桌面端的大流量下载，别抢带宽。",
                       "Keep the machine on and online; pause big downloads on the Pi desktop app.")))

    # 2) 端口
    if port_ok >= 10:
        tips.append(("ok", L("31400—31409 十个端口全通。", "All ten ports 31400–31409 are open."), ""))
    else:
        miss = [str(p.get("port")) for p in (d.get("ports") or []) if not p.get("ok")]
        tips.append(("bad" if port_ok <= 5 else "warn",
                     L("端口只通 %d/10（未通：%s）。" % (port_ok, ", ".join(miss[:4]) or "-"),
                       "Only %d/10 ports open (closed: %s)." % (port_ok, ", ".join(miss[:4]) or "-")),
                     L("① 路由器/云安全组把 31400—31409 的 TCP+UDP 都放行；② Windows 防火墙给 Docker 放行；"
                       "③ 确认 Pi 桌面端「端口」页是 10 个勾绿。",
                       "1) Allow TCP+UDP 31400–31409 in router/cloud security group; 2) allow Docker through "
                       "Windows Firewall; 3) confirm all 10 boxes are green in the Pi desktop app.")))

    # 3) 专网（lag_ms 是节点共识 qset lag，不是本机 ping，措辞必须说清楚）
    if tunnel:
        if lag is None:
            tips.append(("warn",
                         L("专网通道已连通，但读不到共识延迟（容器 /info 里没有 qset.lag_ms）。",
                           "Tunnel is up, but consensus lag is unavailable in /info."),
                         L("多是 Core 刚重启、还没跑满一个 qset；等 2 分钟再点「重新诊断」。",
                           "Usually the core just restarted; wait 2 min and re-diagnose.")))
        elif lag > 3500:
            tips.append(("warn",
                         L("专网通道已通，但共识延迟异常（%s ms，正常 ≤2000 ms）。" % lag,
                           "Tunnel is up but consensus lag is abnormal (%s ms, normal <=2000 ms)." % lag),
                         L("不影响连通，只影响出块效率；检查出口带宽与安全软件限速，或换个更近的中转机。",
                           "Not a connectivity problem, only block efficiency; check uplink bandwidth and "
                           "security-software throttling, or use a closer relay.")))
        elif lag > 2000:
            tips.append(("warn",
                         L("专网通道已通，共识延迟偏高（%s ms，正常 ≤2000 ms），评分上这一项会略扣分。" % lag,
                           "Tunnel is up but latency is high (%s ms, normal <=2000 ms); this item loses a little score." % lag),
                         L("多为出口带宽或跨境线路问题，不影响出块；避开晚高峰会更稳。",
                           "Usually uplink bandwidth or a cross-border route; block production is fine. "
                           "Avoiding peak hours helps.")))
        else:
            tips.append(("ok",
                         L("专网通道正常（共识延迟 %s ms，正常 ≤2000 ms）。" % lag,
                           "Tunnel healthy (consensus lag %s ms, normal <=2000 ms)." % lag), ""))
    else:
        _terr = str(d.get("tunnel_err") or "").strip()
        tips.append(("bad", L("专网通道不通%s" % (("：" + _terr + "。") if _terr else "。"),
                              "Tunnel is down%s" % ((": " + _terr + ".") if _terr else ".")),
                     L("点顶部「节点专网 → 专网设置」，先看服务是否 Running，再看握手有没有超时；"
                       "重启一次 WireGuard 服务通常就好。",
                       "Open Tunnel → Tunnel settings, check the service is Running and whether handshake times out; "
                       "restarting the WireGuard service usually fixes it.")))

    # 4) Peer
    _inb, _outb = d.get("inb"), d.get("outb")
    _split = L("（入站 %s / 出站 %s）" % (_inb if _inb is not None else "--",
                                         _outb if _outb is not None else "--"),
               " (in %s / out %s)" % (_inb if _inb is not None else "--",
                                      _outb if _outb is not None else "--"))
    if peer <= 0:
        tips.append(("bad", L("当前没有任何 Peer 连接%s。" % _split, "No peer connections at all%s." % _split),
                     L("多半是出站被拦：检查代理/VPN 是否把 31403 也带走了，先把全局代理关掉再测。",
                       "Likely outbound blocked: check whether a proxy/VPN also captures 31403; disable global proxy and retest.")))
    elif peer < 8:
        tips.append(("warn", L("Peer 只有 %d 个，偏少（8 个以上算健康）%s。" % (peer, _split),
                               "Only %d peers (8+ is healthy)%s." % (peer, _split)),
                     L("等 10 分钟让节点重新发现对端；长期偏少就把入站 31403 UDP 放行。",
                       "Wait 10 min for peer discovery; if it stays low, open inbound UDP 31403.")))
    else:
        tips.append(("ok", L("Peer %d 个%s，连接健康。" % (peer, _split),
                             "%d peers%s, healthy." % (peer, _split)), ""))

    # 5) 引擎
    if not docker:
        tips.append(("bad", L("Docker 没在运行，节点核心跑不起来。",
                              "Docker is not running; the core cannot run."),
                     L("启动 Docker Desktop，等鲸鱼图标变绿，再点「重新检测」。",
                       "Start Docker Desktop, wait for the whale icon to settle, then Re-check.")))
    elif not core_r:
        tips.append(("warn", L("Docker 在跑，但 Core 容器没起来。",
                               "Docker runs but the Core container is not up."),
                     L("在 Docker Desktop 里启动 pi-consensus 容器，或重启 Pi 桌面端。",
                       "Start the pi-consensus container in Docker Desktop, or restart the Pi desktop app.")))
    else:
        tips.append(("ok", L("Docker 与 Core 都在运行。", "Docker and Core are both running."), ""))

    # 5.5) Pi 官方端口自检（v121 新增分项）
    # 以前只有 apply_cap 把分压到 74，逐项却全是 ✔，用户看不出"到底哪不通"。
    _plv = (d.get("pi_check_lv") or "").strip()
    _pt = (d.get("pi_check") or "").strip().replace("\n", " ")
    if _plv == "bad":
        tips.append(("bad", L("Pi 官方端口自检没通过%s（总分因此封顶 74）"
                              % (("：" + _pt[:70]) if _pt else "。"),
                              "Pi official port self-check failed%s (score capped at 74)."
                              % ((": " + _pt[:70]) if _pt else ".")),
                     L("到 Pi 桌面端「端口」页按红叉逐项处理：路由器/安全组放行 31400—31409 的 TCP+UDP，"
                       "再点官方自检；通过后分数自动回到正常。",
                       "Fix each red cross on the Ports page in the Pi desktop app: allow TCP+UDP 31400–31409 "
                       "on router/security group, then re-run the official check.")))
    elif _plv == "warn":
        tips.append(("warn", L("Pi 官方端口自检结果不确定%s，请再点一次自检确认。"
                               % (("：" + _pt[:70]) if _pt else "。"),
                               "Pi official port self-check inconclusive%s; re-run it."
                               % ((": " + _pt[:70]) if _pt else ".")), ""))

    # 5.6) Core 状态这次没读到时，明确说"是读不到"而不是"没起来"（v121）
    if d.get("core_unknown"):
        tips.append(("warn", L("这次没读到 Core 内部状态（容器 /info 超时），已按「容器还活着」处理，"
                               "不代表 Core 停了。",
                               "Core internal state unreadable this time (/info timeout); treated as alive, "
                               "not as stopped."),
                     L("等 10 秒点「重新诊断」再看一眼；连续两次都读不到，再重启 Docker Desktop。",
                       "Re-check in 10s; if it happens twice in a row, restart Docker Desktop.")))

    # v121：等级 = 「总分档位」与「分项最差」取更差的那个。
    # 否则 26 分冗余会被 min(90) 吃掉：端口只通 6/10、共识延迟 1500ms、落后 500 块
    # 都能算到 90 分，然后正文说"整体健康、可以放着跑" —— 这正是用户说的"AI 乱报平安"。
    _order = {"ok": 0, "warn": 1, "bad": 2}
    _worst = "ok"
    for _i in tips:
        try:
            if _order.get(_i[0], 1) > _order[_worst]:
                _worst = _i[0]
        except (IndexError, TypeError):
            continue
    if _order[_worst] > _order[lv]:
        lv = _worst

    if lv == "ok":
        head = L("整体健康：这台节点的同步、端口、通道、连接都在正常区间，可以放着跑。",
                 "Overall healthy: sync, ports, tunnel and peers are all in the normal range — leave it running.")
    elif lv == "warn":
        head = L("基本可用，但有需要注意的项（见下），不影响出块，建议今天处理掉。",
                 "Usable with warnings (below). Block production is fine; fix them today.")
    else:
        head = L("存在硬故障，节点实际上没在正常工作，按下面的顺序修。",
                 "Hard faults present — the node is not really working; fix in the order below.")
    return lv, score, head, tips


def build_text(d, online=None, online_ts="", online_stale=False, pending=False, err=""):
    """生成整块结论文本（悬浮窗正文）。

    v120 三条硬规则：
    1) 每次都用「当前体检」重新生成，禁止在旧文本上替换数字；
    2) 在线结论必须带采样时间；数据指纹变了就标「已过期」；
    3) 任何一段算不出来只影响这一段，不能把整块正文冻住。
    """
    d = d or {}
    out = []
    try:
        lv, score, head, tips = analyze(d)
    except Exception as e:  # noqa: BLE001
        _log("BUILD EXC %s\n%s" % (e, traceback.format_exc()))
        lv, score, head, tips = "warn", score_of(d), \
            L("结论生成出错（已记录到 ai_debug.log），下面是原始数据。",
              "Diagnosis failed (logged); raw data below."), []
    tag = {"ok": L("健康", "Healthy"), "warn": L("注意", "Attention"), "bad": L("异常", "Critical")}[lv]

    out.append("【%s】%d / 90" % (tag, score))
    if d.get("score_report") is not None:
        out.append(L("（满分 90，与「节点健康 详情」报告同一份分数）",
                     "(out of 90, same score as the Health report)"))
    out.append(L("体检采样：%s · 数据指纹 %s", "Sampled %s · run %s")
               % (sample_ts(d), run_id(d)))
    out.append(head)
    out.append("")

    cap = _cap_reason(d)
    if cap:
        out.append(L("评分封顶：%s", "Score capped: %s") % cap)
        out.append("")

    out.append(L("逐项结论", "Item by item"))
    for item in tips:
        try:
            lvl, msg, fix = item
            mark = {"ok": "✔", "warn": "⚠", "bad": "✘"}.get(lvl, "·")
            out.append("%s %s" % (mark, msg))
            if fix:
                out.append("   " + L("怎么修：", "Fix: ") + fix)
        except Exception:  # noqa: BLE001
            out.append("· %s" % (item,))
    out.append("")

    # V1.66.84：报告里扣了分的项也搬进 AI 结论，免得「AI 说满分、报告 81」看不出差在哪
    _gaps = d.get("report_gaps") or []
    if _gaps:
        out.append(L("报告扣分项（与「节点健康 详情」同一份评分）",
                     "Items that lost points in the Health report"))
        for _g in _gaps:
            try:
                _nm = str(_g.get("name") or "")
                _msg = str(_g.get("msg") or "").replace(chr(10), " ").strip()
                out.append("· %s %g/%g%s" % (_nm, float(_g.get("got") or 0),
                                            float(_g.get("full") or 0),
                                            ("（%s）" % _msg[:90]) if _msg else ""))
            except Exception:  # noqa: BLE001
                continue
        out.append("")

    if online:
        if online_stale:
            out.append(L("在线模型补充（⚠ 采样于 %s，之后数据已变化，仅作参考）" % (online_ts or "--"),
                         "Model addendum (⚠ sampled %s, data changed since)" % (online_ts or "--")))
        else:
            out.append(L("在线模型补充（采样于 %s）" % (online_ts or "--"),
                         "Model addendum (sampled %s)" % (online_ts or "--")))
        out.append(online)
    elif pending:
        out.append(L("⏳ 正在询问在线模型（最长 12 秒，界面不会卡）…",
                     "⏳ Asking the online model (12s max, UI stays responsive)…"))
    else:
        cfg = ai_config()
        if cfg["key"] and cfg["base"]:
            out.append(L("在线模型调用失败，以上为本地规则结论。", "Model call failed; rule-based result shown."))
            if err:
                out.append(L("原因：%s" % err, "Reason: %s" % err))
        else:
            out.append(L("当前为本地规则诊断（不联网）。", "Local rule engine (offline)."))
            out.append(L("接在线模型（谁用谁申请，Key 只存本机）：",
                         "To use an online model (bring your own key, stored locally):"))
            out.append(L("  1) 点窗口右下角「⚙ AI 模型设置」",
                         "  1) Click '⚙ AI model settings' at the bottom right"))
            out.append(L("  2) 选服务商（豆包方舟 / DeepSeek / 本地 Ollama），窗口里会列申请步骤，"
                         "点「打开申请页 ↗」直达",
                         "  2) Pick a provider; the steps and a sign-up link are shown in the dialog"))
            out.append(L("  3) 粘贴 Key → 点「测试连接」→ 绿色成功 → 保存",
                         "  3) Paste the key, hit Test connection, then Save"))
            out.append(L("配置文件路径：%s" % ai_setup.settings_path(),
                         "Config file: %s" % ai_setup.settings_path()))
    return "\n".join(out)


def log_path():
    try:
        return os.path.join(os.path.dirname(ai_setup.settings_path()), "ai_debug.log")
    except Exception:  # noqa: BLE001
        return os.path.join(os.getcwd(), "ai_debug.log")


def _log(msg):
    """把每次调用写进 ai_debug.log，出问题直接看这个文件。"""
    try:
        with open(log_path(), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:  # noqa: BLE001
        pass


def last_record_path():
    try:
        return os.path.join(os.path.dirname(ai_setup.settings_path()), "ai_last.json")
    except Exception:  # noqa: BLE001
        return os.path.join(os.getcwd(), "ai_last.json")


def load_last_record():
    try:
        with open(last_record_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def save_last_record(text="", err="", score=None, model="", rid="", sampled=""):
    """把最近一次诊断落盘；带数据指纹和采样时间，重启后能看出这条结论属于哪次体检。"""
    try:
        data = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "sampled": sampled or "",
            "rid": rid or "",
            "text": text or "",
            "err": err or "",
            "score": score,
            "model": model or "",
        }
        with open(last_record_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        pass


def facts_of(d):
    """把一次体检压成「模型只能照着说话的字段表」，键名自带含义与单位。

    模型编指标（例如把共识 lag 说成「网络延迟 lag_ms」）的根因，是以前只喂了
    score/peer/lag_ms 几个光秃秃的键。这里全部写清楚是什么、单位是什么。
    """
    d = d or {}
    ports = d.get("ports") or []
    try:
        closed = [str(p.get("port")) for p in ports if not p.get("ok")]
    except Exception:  # noqa: BLE001
        closed = []
    return {
        "体检采样时间": sample_ts(d),
        "数据指纹": run_id(d),
        "总分": score_of(d),   # V1.66.86：传给在线模型的分数也用报告口径
        "报告扣分项": [{"项": g.get("name"), "得分": g.get("got"), "满分": g.get("full"),
                        "说明": g.get("msg")}
                       for g in (d.get("report_gaps") or [])],
        "满分": 90,
        "评分封顶原因": _cap_reason(d) or "无",
        "区块": {"落后块数": d.get("lag_blocks"), "本机高度": d.get("local"),
                 "全网高度": d.get("chain")},
        "端口31400到31409": {"已通个数": int(d.get("port_ok") or 0), "总数": 10, "未通": closed},
        "Peer": {"总数": d.get("peer"), "入站": d.get("inb"), "出站": d.get("outb")},
        "节点共识延迟毫秒": d.get("lag_ms"),
        "专网通道": {"已连通": bool(d.get("tunnel_ok")), "错误": d.get("tunnel_err") or ""},
        "Docker引擎可用": bool(d.get("docker_ok")),
        "Core容器运行中": bool(d.get("core_running")),
    }


def call_model_ex(d, timeout=30):
    """返回 (text, err)。err 为中文归因，text 为空表示失败。"""
    cfg = ai_config()
    if not (cfg["base"] and cfg["key"] and cfg["model"]):
        return "", L("未配置在线模型", "No online model configured")
    facts = facts_of(d)
    body = json.dumps({
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": (
                "You are a Pi Network node operations expert writing a health-check verdict for an "
                "ordinary user. Rules:\n"
                "1) Decide only from the fields given; never mention metrics absent from them "
                "(packet loss, bandwidth, CPU temperature, handshake latency, disk I/O) and never "
                "invent field names such as lag_ms.\n"
                "2) The 'node consensus lag' field is the node's own consensus qset lag, not a network "
                "ping; do not describe it as network latency.\n"
                "3) English, at most 120 words, one paragraph, no line breaks, no bullet points.\n"
                "4) First sentence: usable or not, with the score. Second sentence: the one thing to "
                "fix and a single actionable step.\n"
                "5) If everything is normal, the second sentence must be 'No fault found; leave it as is.'\n"
                "6) Do not repeat the JSON, do not output tables.")
                if i18n.is_en() else
                "你是 Pi Network 节点运维专家，正在给一位普通用户写体检结论。规则：\n"
                "1) 只能使用用户给出的字段下结论；字段里没有的指标（丢包率、带宽、CPU 温度、"
                "握手时延、磁盘 IO 等）一律不得提及，也不得自造字段名（例如 lag_ms）。\n"
                "2) 「节点共识延迟毫秒」是节点自身的共识 qset lag，不是网络 ping，不要把它说成网络延迟。\n"
                "3) 简体中文，最多 120 字，不分行不分点。\n"
                "4) 第一句判断「能用 / 不能用」并说明分数；第二句只说最该处理的一项，并给出可以照做的一句话动作。\n"
                "5) 若所有项目都正常，第二句固定写「无故障，保持现状，不用动」。\n"
                "6) 不要复述 JSON，不要输出表格。"},
            {"role": "user", "content": "节点体检字段：%s" % json.dumps(facts, ensure_ascii=False)},
        ],
        "temperature": 0.2,
        "max_tokens": 300,
        # 关掉思考：开思考这次实测 28.7 秒（1348 个推理 token），关掉 3.2 秒，结论质量一样
        "thinking": {"type": "disabled"},
    }).encode("utf-8")
    url = cfg["base"].rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer %s" % cfg["key"],
    })
    try:
        _log("REQ %s model=%s rid=%s" % (url, cfg["model"], run_id(d)))
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
            text = (j.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
        _log("OK %.2fs len=%d" % (time.time() - t0, len(text)))
        return (text, "") if text else ("", L("接口返回空内容", "API returned empty content"))
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        _log("HTTP %s %s" % (e.code, raw[:300]))
        if e.code == 400 and "thinking" in raw.lower():
            # 个别模型不认 thinking 字段：去掉它再试一次
            _log("400 不认 thinking，去掉后重试")
            b2 = json.loads(body.decode("utf-8"))
            b2.pop("thinking", None)
            req2 = urllib.request.Request(url, data=json.dumps(b2).encode("utf-8"), headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer %s" % cfg["key"],
            })
            try:
                t0 = time.time()
                with urllib.request.urlopen(req2, timeout=timeout) as r:
                    j = json.loads(r.read().decode("utf-8"))
                    text = (j.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
                _log("OK(无thinking) %.2fs" % (time.time() - t0))
                return (text, "") if text else ("", L("接口返回空内容", "API returned empty content"))
            except Exception as e2:  # noqa: BLE001
                _log("重试失败 %s" % e2)
                return "", "%s" % e2
        code = ""
        try:
            code = (json.loads(raw).get("error") or {}).get("code", "")
        except Exception:  # noqa: BLE001
            pass
        if e.code == 401:
            return "", L("HTTP 401 · Key 不正确或已被停用", "HTTP 401 · key invalid or disabled")
        if code == "ModelNotOpen":
            return "", L("模型未开通：去方舟控制台「模型开通」勾选并提交",
                    "Model not enabled: tick and submit it in the Ark console")
        if code in ("InvalidEndpointOrModel.NotFound",) or e.code == 404:
            return "", L("模型 ID 不对：%s" % cfg["model"], "Wrong model ID: %s" % cfg["model"])
        if e.code == 429:
            return "", L("HTTP 429 · 触发限流，稍后再试", "HTTP 429 · rate limited, retry later")
        return "", "HTTP %s · %s" % (e.code, (code or raw[:60]))
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__
        _log("EXC %s %s" % (name, str(e)[:300]))
        if "timeout" in name.lower() or "timed out" in str(e).lower():
            return "", L("超时（%d 秒）· 网络到不了方舟，检查代理/VPN" % timeout,
                         "Timeout (%d s) · endpoint unreachable, check proxy/VPN" % timeout)
        return "", "%s · %s" % (name, str(e)[:60])


def call_model(d, timeout=12):
    txt, _ = call_model_ex(d, timeout=timeout)
    return txt


class AskWorker(QThread):
    """后台线程里发请求，界面线程只管渲染，永不冻结。"""
    done = Signal(int, str, str)   # seq, text, err

    def __init__(self, seq, d, parent=None):
        super().__init__(parent)
        self._seq = seq
        self._d = d

    def run(self):  # noqa: D401
        t0 = time.time()
        try:
            txt, err = call_model_ex(self._d)
        except Exception as e:  # noqa: BLE001
            txt, err = "", "%s" % e
            _log("WORKER EXC %s" % e)
        _log("WORKER #%d 结束 %.2fs -> %s" % (self._seq, time.time() - t0, "ok" if txt else ("err:" + err)))
        try:
            self.done.emit(self._seq, txt, err)
        except Exception:  # noqa: BLE001
            pass




# ---------------- 界面 ----------------
class AiPane(QWidget):
    def __init__(self, main=None, parent=None):
        super().__init__(parent)
        self.main = main
        self.dash = getattr(main, "dash", None) if main is not None else None
        self._seq = 0
        self._worker = None
        self._d = {}
        self._asked_once = False
        self._online = None
        self._online_rid = ""
        self._online_ts = ""
        self._rid_at_ask = ""
        self._ts_at_ask = ""
        self._last_ask_t = 0.0
        self._err = ""
        self.build()

    def build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(9)

        head = QHBoxLayout()
        t = QLabel(L("AI 诊断", "AI Diagnose"))
        t.setStyleSheet("font-size:17px;font-weight:800;color:%s;" % C_TEXT)
        head.addWidget(t)
        head.addStretch(1)
        cfg = ai_config()
        on = bool(cfg["base"] and cfg["key"] and cfg["model"])
        self.lbl_mode = QLabel(L("在线模型：%s" % cfg["model"], "Model: %s" % cfg["model"])
                               if on else L("本地规则引擎（离线）", "Local rule engine (offline)"))
        self.lbl_mode.setStyleSheet("font-size:11.5px;color:%s;" % (C_GREEN if on else C_DIM))
        head.addWidget(self.lbl_mode)
        lay.addLayout(head)

        card = QFrame()
        card.setStyleSheet("QFrame{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
                           "stop:0 rgba(60,38,105,0.55),stop:1 rgba(30,20,58,0.55));"
                           "border:1px solid %s;border-radius:12px;}" % C_LINE)
        cv = QHBoxLayout(card)
        cv.setContentsMargins(14, 10, 14, 10)
        self.lbl_lv = QLabel("--")
        self.lbl_lv.setStyleSheet("font-size:22px;font-weight:800;color:%s;border:0;" % C_GREEN)
        cv.addWidget(self.lbl_lv)
        self.lbl_head = QLabel("")
        self.lbl_head.setWordWrap(True)
        self.lbl_head.setStyleSheet("font-size:13px;color:%s;border:0;" % C_TEXT)
        cv.addWidget(self.lbl_head, 1)
        lay.addWidget(card)

        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setStyleSheet(
            "QTextEdit{background:#140e28;border:1px solid %s;border-radius:10px;"
            "color:%s;font-size:13px;padding:10px;}" % (C_LINE, C_TEXT))
        lay.addWidget(self.txt, 1)

        bar = QHBoxLayout()
        b1 = QPushButton(L("重新诊断", "Re-diagnose"))
        b2 = QPushButton(L("复制结论", "Copy"))
        b3 = QPushButton(L("⚙ AI 模型设置", "⚙ AI model settings"))
        for b in (b1, b2, b3):
            b.setFixedHeight(34)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3a2a63,stop:1 #4b2f86);"
                "color:#e6dbff;border:1px solid #6a4cb0;border-radius:9px;font-size:13px;"
                "font-weight:700;padding:0 14px;}"
                "QPushButton:hover{background:#5b3aa8;color:#fff;}")
        b1.clicked.connect(self.recheck)
        b2.clicked.connect(self.copy_text)
        b3.clicked.connect(self.open_setup)
        bar.addWidget(b1)
        bar.addWidget(b2)
        bar.addWidget(b3)
        bar.addStretch(1)
        lay.addLayout(bar)

        self.refresh(None)

    def refresh(self, dash=None, ask=None, force=False):
        if dash:
            self.dash = dash
        d = self.dash or {}
        if not d:
            self.lbl_lv.setText("--")
            self.lbl_lv.setStyleSheet("font-size:22px;font-weight:800;color:%s;border:0;" % C_DIM)
            self.lbl_head.setText(L("还没有体检数据：先回主界面点一次「重新检测」。",
                                    "No check data yet: run Re-check on the main screen first."))
            self.txt.setPlainText("")
            return
        try:
            cfg = ai_config()
            online_ok = bool(cfg["base"] and cfg["key"] and cfg["model"])
            rid = run_id(d)
            running = self._worker is not None and self._worker.isRunning()
            stale = bool(self._online) and bool(self._online_rid) and self._online_rid != rid

            if ask is None:
                ask = not self._asked_once
            # v120 自动诊断：体检指纹变了（隧道断/恢复、分数变化、端口掉线）且窗口开着，
            # 就自动重问一次模型，不再等用户点。20 秒内最多一次，避免抛请求风暴。
            auto = bool(online_ok and stale and not running and not ask and self.isVisible()
                        and (time.time() - (self._last_ask_t or 0)) > 20)
            do_ask = bool(online_ok and not running and (ask or auto or force))

            # 先把正文算出来，再统一改界面：
            # 以前是「先刷标题、后生成正文」，正文一抛异常，就变成上面变了下面不动。
            try:
                if do_ask:
                    text = build_text(d, pending=True)
                else:
                    text = build_text(d, self._online, self._online_ts, stale,
                                      err=self._err)
            except Exception as e:  # noqa: BLE001
                _log("RENDER EXC %s\n%s" % (e, traceback.format_exc()))
                text = L("结论渲染失败：%s\n（已写入 ai_debug.log）" % e,
                         "Render failed: %s (logged)" % e)

            lv, score, head, _ = analyze(d)
            color = {"ok": C_GREEN, "warn": C_GOLD, "bad": C_RED}[lv]
            self.lbl_lv.setText("%d/90" % score)
            self.lbl_lv.setStyleSheet("font-size:22px;font-weight:800;color:%s;border:0;" % color)
            self.lbl_head.setText(head)
            self.txt.setPlainText(text)
            self._d = d

            if do_ask:
                self._asked_once = True
                self._ask(d, rid, sample_ts(d))
        except Exception as e:  # noqa: BLE001
            _log("REFRESH EXC %s\n%s" % (e, traceback.format_exc()))

    def _ask(self, d, rid=None, ts=None):
        """后台请求一次，返回时按 seq 丢弃过期结果，避免连点叠加。"""
        self._seq += 1
        seq = self._seq
        self._rid_at_ask = rid or run_id(d)
        self._ts_at_ask = ts or sample_ts(d)
        self._last_ask_t = time.time()
        try:
            if self._worker is not None and self._worker.isRunning():
                self._worker.done.disconnect()
        except Exception:  # noqa: BLE001
            pass
        w = AskWorker(seq, dict(d), self)
        w.done.connect(self._on_ask_done)
        self._worker = w
        _log("ASK #%d 发起请求 rid=%s" % (seq, self._rid_at_ask))
        w.start()
        # 看门狗：35 秒还没回来就明确报超时，界面绝不一直挂着"正在询问"
        QTimer.singleShot(35000, lambda: self._watchdog(seq))

    def _watchdog(self, seq):
        if seq != self._seq:
            return
        w = self._worker
        if w is not None and w.isRunning():
            _log("WATCHDOG #%d 线程仍在运行，判定卡死" % seq)
            d = self._d or {}
            self._err = "请求超过 35 秒未返回，已放弃（详见程序目录 ai_debug.log）"
            self._online = None
            self._online_rid = ""
            try:
                self.txt.setPlainText(build_text(d, None, err=self._err))
            except Exception as e:  # noqa: BLE001
                _log("WATCHDOG RENDER EXC %s" % e)

    def _on_ask_done(self, seq, text, err):
        if seq != self._seq:
            return
        d = self._d or {}
        self._online = text or None
        self._err = err or ""
        # 结论绑定「这次请求对应的体检指纹」，指纹一变即过期，不允许接着用。
        self._online_rid = self._rid_at_ask if text else ""
        self._online_ts = self._ts_at_ask
        _log("DONE #%d rid=%s ts=%s err=%s" % (seq, self._online_rid, self._online_ts, self._err))
        try:
            self.txt.setPlainText(build_text(d, self._online, self._online_ts, False,
                                             err=self._err))
        except Exception as e:  # noqa: BLE001
            _log("DONE RENDER EXC %s\n%s" % (e, traceback.format_exc()))
        try:
            save_last_record(text=text or "", err=err or "", score=d.get("score"),
                             model=ai_config().get("model", ""),
                             rid=self._online_rid, sampled=self._online_ts)
        except Exception:  # noqa: BLE001
            pass

    def recheck(self):
        """手动「重新诊断」：拉一次最新体检，再强制问一次模型。"""
        self._asked_once = True
        if self.main is not None and hasattr(self.main, "check_once"):
            try:
                self.main.check_once()
            except Exception:  # noqa: BLE001
                pass
        self.refresh(self.dash, ask=True, force=True)

    def open_setup(self):
        """打开模型设置对话框；保存成功后立刻重跑一次诊断。"""
        try:
            dlg = ai_setup.AiSetupDialog(self)
            if dlg.exec():
                cfg = ai_config()
                on = bool(cfg["base"] and cfg["key"] and cfg["model"])
                try:
                    self.lbl_mode.setText(
                        L("在线模型：%s" % cfg["model"], "Model: %s" % cfg["model"])
                        if on else L("本地规则引擎（离线）", "Local rule engine (offline)"))
                    self.lbl_mode.setStyleSheet(
                        "font-size:11.5px;color:%s;" % (C_GREEN if on else C_DIM))
                except Exception:  # noqa: BLE001
                    pass
                self.refresh(self.dash, ask=True)
        except Exception:  # noqa: BLE001
            pass

    def copy_text(self):
        try:
            QApplication.clipboard().setText(self.txt.toPlainText())
        except Exception:  # noqa: BLE001
            pass


class ConfirmDialog(QDialog):
    """二次确认窗：主界面点「AI 诊断」先弹这个，点「开始诊断」才真的跳进去并发请求。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(L("AI 诊断 · 确认", "AI Diagnose · Confirm"))
        self.setModal(True)
        self.setMinimumWidth(400)
        self.setStyleSheet(
            "QDialog{background:#1b1430;}"
            "QLabel{color:#e6dbff;}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)

        t = QLabel(L("要发起一次在线诊断吗？", "Run an online diagnosis now?"))
        t.setStyleSheet("font-size:15px;font-weight:800;color:#e6dbff;")
        lay.addWidget(t)

        cfg = ai_config()
        on = bool(cfg["base"] and cfg["key"] and cfg["model"])
        info = (L("模型：%s\n这次会把体检结果发给在线模型，约 3～8 秒，期间界面可正常操作。"
                  % cfg["model"],
                  "Model: %s\nYour check result will be sent to the model, about 3-8 s."
                  % cfg["model"])
                if on else
                L("当前只配置了本地规则引擎（离线），不会联网。\n要接在线模型请点「⚙ AI 模型设置」。",
                  "Local rule engine only (offline). No network request."))
        d = QLabel(info)
        d.setWordWrap(True)
        d.setStyleSheet("font-size:12.5px;color:#b9aee0;")
        lay.addWidget(d)

        # 上：设置　下：启用（按用户要求竖排）
        self.goto = False
        b_set = QPushButton(L("⚙ 设置 · 模型与 Key", "⚙ Settings · model & key"))
        b_ok = QPushButton(L("▶ 启用 · 开始在线诊断", "▶ Enable · run online diagnosis"))
        for b in (b_set, b_ok):
            b.setFixedHeight(36)
            b.setCursor(Qt.PointingHandCursor)
        b_set.setStyleSheet(
            "QPushButton{background:#241a3f;color:#c9b8f2;border:1px solid #5d47a0;"
            "border-radius:9px;font-size:13px;font-weight:600;}"
            "QPushButton:hover{background:#33254f;color:#fff;}")
        b_ok.setStyleSheet(
            "QPushButton{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #6a4cb0,stop:1 #8b5cf6);"
            "color:#fff;border:1px solid #9b7ce0;border-radius:9px;font-size:13.5px;"
            "font-weight:800;}"
            "QPushButton:hover{background:#7c5ac8;}")
        lay.addWidget(b_set)
        lay.addWidget(b_ok)

        b_no = QPushButton(L("取消", "Cancel"))
        b_no.setCursor(Qt.PointingHandCursor)
        b_no.setFixedHeight(26)
        b_no.setStyleSheet(
            "QPushButton{background:transparent;color:#8d80b5;border:0;font-size:12px;}"
            "QPushButton:hover{color:#cfc3f0;}")

        def _goto_setup():
            self.goto = True
            self.reject()

        def _go():
            # 没配置模型时，下面这个"启用"等价于去设置
            if on:
                self.accept()
            else:
                _goto_setup()

        b_set.clicked.connect(_goto_setup)
        b_ok.clicked.connect(_go)
        b_no.clicked.connect(self.reject)
        sub = QHBoxLayout()
        sub.addStretch(1)
        sub.addWidget(b_no)
        lay.addLayout(sub)


def open_setup_dialog(parent=None):
    """跳到 AI 模型设置窗，返回是否保存成功。"""
    try:
        dlg = ai_setup.AiSetupDialog(parent)
        return dlg.exec() == QDialog.Accepted
    except Exception:  # noqa: BLE001
        return False


def ask_confirm(parent=None):
    """返回 True 表示用户二次确认，可以开始诊断。设置窗里保存成功后自动接着诊断。"""
    try:
        dlg = ConfirmDialog(parent)
        ok = dlg.exec() == QDialog.Accepted
        if dlg.goto:
            if open_setup_dialog(parent):
                dlg2 = ConfirmDialog(parent)
                return dlg2.exec() == QDialog.Accepted
            return False
        return ok
    except Exception:  # noqa: BLE001
        return True
