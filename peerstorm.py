# -*- coding: utf-8 -*-
"""Peer 风暴守护（V1.66.51）

为什么加这个模块：
  实测（2026-12-17）节点端口 31400-31409 上同时挂着
    166 条 SYN_SENT（全部由 com.docker.backend 发出，目标 166 个不同公网 IP，端口 31402）
    226 条 TIME_WAIT、103 条 FIN_WAIT_2
  说明 core 正在对一大票"候选对端"同时发起握手，绝大多数连不上，握手一直挂着。
  Peer 一旦爬到 25~30 以上，这种半开连接会成倍增长，把 Windows 的动态端口 /
  Docker 端口代理 / 家用路由器 NAT 表（普通路由器 1000 个上下）挤爆，
  于是一批已经连好的对端被一起挤掉 —— 表现就是"Peer 30 多突然掉到 出站 7、入站 0"。

本模块只做两件事，不碰任何配置、不碰防火墙、不改 Pi 的 peer 上限：
  1) 记账：每 15 秒采一次 /peers + 节点端口上的半开连接数，事件写进
     %APPDATA%\\AihuNode\\peer_storm.jsonl，事后能看"哪一刻、多少条、怎么掉的"。
  2) 自愈（V1.66.77 起改为「看高度定生死」）：只有在
       「入站 = 0 且 出站 < 8 且 本地高度 10 分钟没有增长」三者同时成立，
        并且隔 30 秒再采一次仍然如此（二次确认）时，才重启节点容器
        （和界面「重启 Core」同一动作），把半开队列清空、强制重新登记地址。
     任何入站 ≥ 1 的时刻一律不动手；入站 0 但高度在涨，只告警不重启。
     全局上限：每小时 1 次、每天 3 次，超了只报不动，重启前后都留痕。

命令行自测：  python peerstorm.py

V1.66.77 追加：
  3) 公网 IP 变化监测（原 V1.66.51 的"快愈"改成"只观察"）。国内家用宽带的公网
     IP 天天变，一变网络侧登记就过期、入站归零。所以每 5 分钟取一次 IP；发现变了
     只记账 + 观察 30 分钟，不直接重启。真的连不动了，由"高度不涨"那条主判据接手。
  4) 判据中心化：唯一会自动重启的情况是「入站 0 + 出站 <8 + 本地高度 10 分钟没涨」，
     并经过 30 秒二次确认；读不到高度视为"判不了"，只告警不动手。
"""

import json
import os
import re
import threading
import time

import core

try:
    from PySide6.QtCore import QTimer
except Exception:  # noqa: BLE001
    QTimer = None

INTERVAL = 15            # 采样间隔（秒）
COOLDOWN = 1200          # 两次自动重启之间至少 20 分钟
DAILY_CAP = 3            # 每天最多自动重启次数（v677：4 → 3）
HOUR_CAP = 1             # v677：全局每小时最多自动重启 1 次（三条规则共用这一个闸）
STORM_SYN = 45           # 半开连接达到这个数就算"风暴"
BLACKOUT_NEED = 120      # 出站<8 且入站=0 持续多久才进入"疑似死局"观察（秒）
HEIGHT_STALL = 600       # v677：本地高度多久没有增长才算真死局（10 分钟）
HEIGHT_POLL = 120        # v677：多久读一次本地高度（秒）
CONFIRM_WAIT = 30        # v677：二次确认间隔，前后两次采样都异常才动手（秒）
IN0_ALERT = 900          # 入站 0 持续 15 分钟先提示
IN0_HEAL = 2700          # 入站 0 持续 45 分钟：只告警，不自动重启（v677 改）
IP_OBSERVE = 1800        # v677：公网 IP 变化后只观察 30 分钟，不直接重启
CFG_WANT = 8             # MAX_ADDITIONAL_PEER_CONNECTIONS 官方默认值

# ---- 公网 IP 变化 → 只观察，不重启（V1.66.77 起）----
# 国内家用宽带（联通/电信/移动）公网 IP 天天变，甚至一天换几次。IP 一变，
# 网络侧"这台节点登记在哪个地址"的记录就过期，入站会归零，通常 30~60 分钟自己回来。
# 这段时间里高度一直在涨、出块完全正常，重启只会把一次正常出块打断成一次重新追赶。
# 所以 IP 变化只记账 + 观察；真连不动了由"高度 10 分钟不涨"那条主判据接手。
IP_POLL = 300            # 多久取一次公网 IP（core.public_ip 自带 120 秒缓存）

_LOCK = threading.Lock()
_MSGS = []               # 待写到日志的消息（主线程消费）
_LAST = {}               # 最新一次采样，给界面/其它模块看

# 在线率账本（V1.66.51）：{日期: [正常次数, 总次数]}
_ONLINE = {}
_ONLINE_DIRTY = False


def _online_load():
    global _ONLINE
    try:
        with open(_online_path(), "r", encoding="utf-8") as f:
            v = json.load(f)
        if isinstance(v, dict):
            _ONLINE = {str(k): [int(x[0]), int(x[1])] for k, x in v.items()
                       if isinstance(x, (list, tuple)) and len(x) == 2}
    except Exception:  # noqa: BLE001
        _ONLINE = {}


def _appdata_path():
    base = os.path.join(os.environ.get("APPDATA", ""), "AihuNode")
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(base, "peer_storm.jsonl")


def _ip_memo_path():
    """上次记下的公网 IP（落盘，程序重启后仍能判断"变没变"）。"""
    base = os.path.join(os.environ.get("APPDATA", ""), "AihuNode")
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(base, "public_ip.txt")


def _ip_memo_read():
    try:
        with open(_ip_memo_path(), "r", encoding="utf-8") as f:
            return (f.read() or "").strip() or None
    except Exception:  # noqa: BLE001
        return None


def _ip_memo_write(ip):
    try:
        with open(_ip_memo_path(), "w", encoding="utf-8") as f:
            f.write(ip or "")
    except Exception:  # noqa: BLE001
        pass


def _archive_path():
    """人可读的「故障档案」：每次异常、判定、动作、恢复结果都追加一节，用户随时能翻。"""
    base = os.path.join(os.environ.get("APPDATA", ""), "AihuNode")
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(base, "故障档案.md")


def archive(title, lines):
    """追加一节故障记录（只追加，不覆盖；失败不影响主流程）。"""
    try:
        p = _archive_path()
        new = not os.path.exists(p)
        with open(p, "a", encoding="utf-8") as f:
            if new:
                f.write("# 爱护节点 · 故障档案\n\n"
                        "本文件由「Peer 风暴守护」自动写入：每条故障都包含 现象 / 判定 / 动作 / 结果。\n\n")
            f.write("## %s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), title))
            for ln in lines:
                f.write("- %s\n" % ln)
            f.write("\n")
    except Exception:  # noqa: BLE001
        pass


def _online_path():
    """按天累计在线采样（V1.66.51）：{日期: [正常次数, 总次数]}，用于算近 30 天在线率。"""
    base = os.path.join(os.environ.get("APPDATA", ""), "AihuNode")
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(base, "online_days.json")


def online_record(ok, flush=False):
    """记一次在线采样；flush=True 时落盘（其余时候每 5 分钟由 worker 落一次）。"""
    global _ONLINE, _ONLINE_DIRTY
    d = time.strftime("%Y-%m-%d")
    rec = _ONLINE.get(d)
    if not rec:
        rec = [0, 0]
        _ONLINE[d] = rec
    rec[1] += 1
    if ok:
        rec[0] += 1
    _ONLINE_DIRTY = True
    if flush:
        online_flush()


def online_flush():
    global _ONLINE_DIRTY
    try:
        with open(_online_path(), "w", encoding="utf-8") as f:
            json.dump(_ONLINE, f, ensure_ascii=False)
        _ONLINE_DIRTY = False
    except Exception:  # noqa: BLE001
        pass


def online_rate(days=30):
    """近 N 天在线率：返回 (百分比 或 None, 有样本的天数)。样本不足时按实际天数算。"""
    cut = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    ok = tot = nd = 0
    for d, (o, n) in _ONLINE.items():
        if d >= cut and n > 0:
            ok += o
            tot += n
            nd += 1
    if not tot:
        return None, 0
    return (100.0 * ok / tot), nd


def _write_event(ev):
    try:
        with open(_appdata_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _node_syn(name):
    """数节点端口上别人还没应答的握手（SYN_SENT）。返回 (syn, timewait)。"""
    code, out = core._run("netstat -ano", timeout=25)
    if code != 0:
        return None, None
    syn = tw = 0
    for line in out.splitlines():
        if "TCP" not in line:
            continue
        if not re.search(r":3140[0-9]\b", line):
            continue
        if "SYN_SENT" in line or "SYN_SENT" in line.upper():
            syn += 1
        elif "TIME_WAIT" in line:
            tw += 1
    return syn, tw


def _core_cfg(name):
    """读容器里 stellar-core.cfg 的 MAX_ADDITIONAL_PEER_CONNECTIONS；读不到返回 None。

    Pi 官方默认是 8，含义是"在目标 8 个出站之外最多再多连 N 个"。
    调到 24 就等于允许 core 同时向上百个候选地址发起握手 —— 这是 Peer 冲到 30+
    和握手风暴的直接放大器（Pro U 那台就是 24）。
    """
    if not name:
        return None
    code, out = core._run('docker exec %s sh -c "cat /opt/stellar/core/etc/stellar-core.cfg"' % name,
                          timeout=25)
    if code != 0 or not out:
        return None
    m = re.search(r"MAX_ADDITIONAL_PEER_CONNECTIONS\s*=\s*(\d+)", out)
    if m:
        return int(m.group(1))
    return CFG_WANT          # 配置里没写这一行 = Pi 自带默认 8


class _Worker(threading.Thread):
    def __init__(self):
        threading.Thread.__init__(self, daemon=True)
        self.peak = 0
        self.peak_ts = 0
        self.bad_since = 0.0
        self.restarts = 0
        self.last_restart = 0.0
        self.last_storm_ts = 0.0
        self.storm_hits = 0
        self.in0_since = 0.0
        self.in0_alerted = False
        self.cfg_checked = None
        self.heal = None                     # 待复查的自愈动作 {ts, what, why}
        self.online_flush_ts = 0.0
        self.ip_last = _ip_memo_read()      # 上次记下的公网 IP（可能为空）
        self.ip_new = None
        self.ip_checked = 0.0
        self.ip_change_ts = 0.0
        self.day = time.strftime("%Y-%m-%d")
        self.note = ""
        # v677：高度判据
        self.h_checked = 0.0                 # 上次读高度的时间
        self.h_val = None                    # 最近一次读到的本地高度
        self.h_ts = 0.0                      # 高度最后一次增长的时间
        self.h_stall = False                 # 当前是否判定为"高度停滞"
        # v677：二次确认（隔 30 秒再采一次，两次都异常才动手）
        self.confirm_at = 0.0
        self.confirm_ok = False
        # v677：全局重启记录（小时闸/日闸共用）
        self.restart_hist = []

    def _say(self, msg, en=None):
        with _LOCK:
            _MSGS.append((msg, en or msg))

    def run(self):
        while True:
            try:
                self._tick()
            except Exception as e:  # noqa: BLE001
                self._say("Peer 守护异常：%s" % str(e)[:80],
                          "Peer guard error: %s" % str(e)[:80])
            time.sleep(INTERVAL)

    def _tick(self):
        now = time.time()
        today = time.strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.restarts = today, 0

        # ---- 公网 IP 变化监测（V1.66.51；v677 改为只观察不重启）----
        # IP 一变，入站登记就过期，通常 30~60 分钟自己回来；这期间高度照涨、出块正常。
        if not self.ip_checked or now - self.ip_checked > IP_POLL:
            self.ip_checked = now
            try:
                cur = core.public_ip()
            except Exception:  # noqa: BLE001
                cur = None
            if cur:
                if self.ip_last and cur != self.ip_last:
                    self.ip_new = cur
                    self.ip_change_ts = now
                    self._say("公网 IP 变了：%s → %s。网络侧还记着旧地址，入站会暂时归零，一般 %d 分钟内自己恢复；"
                              "本次只记账观察，不重启 Core（真连不动了由「高度不涨」那条判据接手）"
                              % (self.ip_last, cur, int(IP_OBSERVE // 60)),
                              "Public IP changed: %s -> %s. The network still holds the old address, so inbound "
                              "drops; usually recovers within %d min. Recorded and observed only, no restart."
                              % (self.ip_last, cur, int(IP_OBSERVE // 60)))
                    _write_event({"ts": int(now), "kind": "ip_change",
                                  "old": self.ip_last, "new": cur})
                    archive("公网 IP 变化 · 入站登记过期（只观察）", [
                        "现象：公网 IP 从 %s 变成 %s" % (self.ip_last, cur),
                        "判定原因：网络侧还记着旧地址，外部节点连不到本机，入站会暂时归零",
                        "动作：只记账并观察 %d 分钟，不重启 Core" % int(IP_OBSERVE // 60),
                        "说明：这期间本地高度照涨、出块正常，重启只会打断一次正常出块"])
                self.ip_last = cur
                _ip_memo_write(cur)

        # ---- v677：本地高度采样（判"生不生病"的唯一硬证据）----
        if not self.h_checked or now - self.h_checked > HEIGHT_POLL:
            self.h_checked = now
            h = None
            try:
                h, _note = core._height_local_core()
            except Exception:  # noqa: BLE001
                h = None
            if h:
                if h != self.h_val:
                    self.h_val = h
                    self.h_ts = now
                    self.h_stall = False
                elif self.h_ts and now - self.h_ts >= HEIGHT_STALL:
                    if not self.h_stall:
                        self._say("本地高度 %d 已经 %d 分钟没有增长（不是在追赶、是停住了）"
                                  % (h, int((now - self.h_ts) // 60)),
                                  "Local height %d has not moved for %d min (stalled, not catching up)"
                                  % (h, int((now - self.h_ts) // 60)))
                        _write_event({"ts": int(now), "kind": "height_stall",
                                      "height": h, "secs": int(now - self.h_ts)})
                    self.h_stall = True

        pv = core.peer_split()
        if not pv or pv.get("src") != "core-peers":
            return                      # 读不到真读数就不判，免得误伤
        inb, outb = int(pv.get("inb") or 0), int(pv.get("outb") or 0)
        peer = inb + outb
        # 在线率账本：有连接就算在线（出站或入站任一 >0）
        online_record(peer > 0)
        if now - self.online_flush_ts > 300:
            self.online_flush_ts = now
            online_flush()
        syn = tw = None
        if peer >= 10:
            syn, tw = _node_syn(pv.get("container") or "")
        with _LOCK:
            _LAST.clear()
            _LAST.update({"ts": now, "inb": inb, "outb": outb, "peer": peer,
                          "syn": syn, "tw": tw, "bad_since": self.bad_since,
                          "restarts_today": self.restarts})

        if peer > self.peak:
            self.peak, self.peak_ts = peer, now
        elif now - self.peak_ts > 900:  # 15 分钟没有新高就把峰值衰减掉
            self.peak = peer

        # ---- 自愈后复查：动作到底有没有把问题真正解决（V1.66.51）----
        if self.heal:
            el = now - self.heal["ts"]
            if inb > 0 and outb >= 4:
                _write_event({"ts": int(now), "kind": "heal_ok", "what": self.heal["what"],
                              "secs": int(el), "inb": inb, "outb": outb})
                archive("自愈成功 · %s" % self.heal["what"],
                        ["判定原因：%s" % self.heal["why"],
                         "恢复用时：%d 分 %d 秒" % (int(el // 60), int(el % 60)),
                         "恢复时读数：入站 %d / 出站 %d" % (inb, outb)])
                self._say("自愈生效：%s，恢复用时 %d 分（入站 %d / 出站 %d）"
                          % (self.heal["what"], int(el // 60), inb, outb),
                          "Self-heal worked: %s, recovered in %d min (in %d / out %d)"
                          % (self.heal["what"], int(el // 60), inb, outb))
                self.heal = None
            elif el >= 900:
                _write_event({"ts": int(now), "kind": "heal_fail", "what": self.heal["what"],
                              "secs": int(el), "inb": inb, "outb": outb})
                archive("自愈未生效 · %s" % self.heal["what"],
                        ["判定原因：%s" % self.heal["why"],
                         "动作后 15 分钟仍没有入站",
                         "当前读数：入站 %d / 出站 %d" % (inb, outb),
                         "下一步：核对光猫/路由器 31400-31409 是否仍映射到本机当前内网 IP；"
                         "核对公网 IP 是否被运营商换成大内网（CGNAT）"])
                self._say("自愈未生效：%s，15 分钟仍无入站，已写进故障档案等人工核对"
                          % self.heal["what"],
                          "Self-heal did not work: %s, still no inbound after 15 min "
                          "(logged for manual check)" % self.heal["what"])
                self.heal = None

        storm = bool(syn and syn >= STORM_SYN)
        blackout = outb <= 7 and inb == 0

        # 记录：从高位塌下来（峰值 25+ → 现在 10 以下）
        if self.peak >= 25 and peer <= 10 and outb <= 7:
            self._say("Peer 跌落：峰值 %d → 现在 %d（出站 %d / 入站 %d），半开 %s 条"
                      % (self.peak, peer, outb, inb, syn if syn is not None else "?"),
                      "Peer collapse: peak %d -> now %d (out %d / in %d), half-open %s"
                      % (self.peak, peer, outb, inb, syn if syn is not None else "?"))
            _write_event({"ts": int(now), "kind": "collapse", "peak": self.peak,
                          "inb": inb, "outb": outb, "syn": syn, "tw": tw})
            archive("Peer 跌落 · 高位塌陷", [
                "现象：Peer 峰值 %d → 现在 %d（出站 %d / 入站 %d）" % (self.peak, peer, outb, inb),
                "当时节点端口半开握手 %s 条（目标多为已关端口/死地址）" % (syn if syn is not None else "?"),
                "判定原因：core 同时向大量候选地址握手，把家用路由器 NAT 会话表挤满，"
                "已连好的对端被一起挤掉",
                "动作：已记账；若继续恶化成死局（出站≤7 且入站 0 满 2 分钟）会自动重启 Core"])
            self.peak, self.peak_ts = peer, now

        if storm:
            self.storm_hits += 1
            # 同一场风暴只报一次，30 分钟内不再重复写日志（数字仍每秒更新）
            if now - self.last_storm_ts > 1800:
                self.last_storm_ts = now
                self.storm_hits = 0
                self._say("Peer 风暴：节点端口上半开握手 %d 条、TIME_WAIT %s 条（Peer %d，出站 %d）"
                          % (syn, tw, peer, outb),
                          "Peer storm: %d half-open handshakes, %s TIME_WAIT (Peer %d, out %d)"
                          % (syn, tw, peer, outb))
                _write_event({"ts": int(now), "kind": "storm", "inb": inb, "outb": outb,
                              "peer": peer, "syn": syn, "tw": tw})

        # ---- 配置体检：MAX_ADDITIONAL_PEER_CONNECTIONS 是不是官方默认 8 ----
        if self.cfg_checked is None or now - self.cfg_checked > 1800:
            self.cfg_checked = now
            v = _core_cfg(pv.get("container") or "")
            if v and v != CFG_WANT:
                self._say("配置提醒：MAX_ADDITIONAL_PEER_CONNECTIONS = %d（官方默认 %d）。"
                          "这个值越大，core 同时向上百个候选地址发握手越多，Peer 越容易冲高再塌。"
                          "本程序不自动改配置，建议改回 %d 后重启 Core。" % (v, CFG_WANT, CFG_WANT),
                          "Config note: MAX_ADDITIONAL_PEER_CONNECTIONS = %d (official default %d). "
                          "Higher values make Core dial far more candidates, so peers spike then collapse. "
                          "Not auto-changed; consider restoring %d and restarting Core." % (v, CFG_WANT, CFG_WANT))
                _write_event({"ts": int(now), "kind": "cfg", "max_add": v, "want": CFG_WANT})
            elif v == CFG_WANT:
                self._say("配置正常：MAX_ADDITIONAL_PEER_CONNECTIONS = 8（官方默认）",
                          "Config OK: MAX_ADDITIONAL_PEER_CONNECTIONS = 8 (official default)")

        # ---- 入站长期为 0：公网入口没被网络登记上（端口映射断了 / 内网 IP 变了 / 公网 IP 变了）----
        # v677：这里只告警、不重启。入站 0 但高度在涨 = 能出块、只是外面连不进来，
        # 重启帮不上忙（问题在路由/映射/登记），反而会打断一次正常出块。
        if inb == 0 and outb >= 8:
            if not self.in0_since:
                self.in0_since = now
                _write_event({"ts": int(now), "kind": "in0_start", "inb": 0, "outb": outb})
            dur = now - self.in0_since
            if dur >= IN0_ALERT and not self.in0_alerted:
                self.in0_alerted = True
                moving = "本地高度在涨（%s），出块正常" % self.h_val if not self.h_stall else "本地高度也停住了"
                self._say("入站已经 0 分 %d 分钟（出站 %d，%s）：公网入口没被网络登记上。"
                          "这不是重启能解决的，先核对光猫/路由器 31400-31409 是否还映射到本机现在的内网 IP、"
                          "公网 IP 有没有变、运营商是不是换成了大内网（CGNAT）"
                          % (int(dur // 60), outb, moving),
                          "Inbound 0 for %d min (out %d, %s): the public entry is not registered. "
                          "A restart cannot fix this - check the router port mapping target, the public IP, "
                          "and whether the ISP switched you to CGNAT"
                          % (int(dur // 60), outb, "height still rising" if not self.h_stall else "height stalled"))
                archive("入站长期为 0 · 只告警不重启", [
                    "现象：入站为 0 已 %d 分钟（出站 %d）" % (int(dur // 60), outb),
                    "判定原因：公网入口长期没被网络登记；%s" % moving,
                    "动作：不重启 Core（重启修不了端口映射/登记问题）",
                    "下一步：核对 31400-31409 端口映射目标、公网 IP、是否被换成 CGNAT"])
        elif inb > 0:
            self.in0_since = 0.0
            self.in0_alerted = False

        # ---- 自愈：三项同时成立才动手（v677）----
        if not blackout:
            self.bad_since = 0.0
            self.confirm_at = 0.0
            self.confirm_ok = False
            return
        if not self.bad_since:
            self.bad_since = now
            _write_event({"ts": int(now), "kind": "blackout_start", "inb": inb, "outb": outb, "syn": syn})
            return
        stuck = now - self.bad_since
        if stuck < BLACKOUT_NEED:
            return

        # 判据①：高度必须判定为"停滞"，否则一律不动手
        if not self.h_ts or not self.h_stall:
            if not self.note:
                self._say("连接死局 %d 秒（出站 %d / 入站 0），但本地高度%s，判定为「能出块、只是没人连进来」，不重启"
                          % (stuck, outb, "在涨（%s）" % self.h_val if self.h_val else "暂时读不到"),
                          "Dead connection state %ds, but local height is %s - still producing blocks, "
                          "no restart" % (stuck, "rising (%s)" % self.h_val if self.h_val else "unreadable"))
                self.note = "height_ok"
            return
        self.note = ""

        # 判据②：二次确认（隔 30 秒再采一次，两次都必须仍异常）
        if not self.confirm_at:
            self.confirm_at = now
            self._say("复核中：连接死局 %d 秒 + 本地高度已 %d 分钟不涨，30 秒后再确认一次，仍异常才重启"
                      % (stuck, int((now - self.h_ts) // 60)),
                      "Verifying: dead state %ds and height stalled %d min; re-checking in 30s before acting"
                      % (stuck, int((now - self.h_ts) // 60)))
            return
        if not self.confirm_ok:
            if now - self.confirm_at < CONFIRM_WAIT:
                return
            self.confirm_ok = True
            _write_event({"ts": int(now), "kind": "confirm_ok", "stuck": int(stuck),
                          "height": self.h_val, "stall_secs": int(now - self.h_ts)})

        # 判据③：全局小时闸 + 日闸（三条规则共用）
        self.restart_hist = [t for t in self.restart_hist if now - t < 3600]
        if len(self.restart_hist) >= HOUR_CAP:
            if not self.note:
                self._say("需要重启 Core，但最近 1 小时已经自动重启过 %d 次，本次只告警不动手"
                          % len(self.restart_hist),
                          "Restart needed, but %d auto-restart(s) already in the last hour; reporting only"
                          % len(self.restart_hist))
                self.note = "hour_cap"
            return
        if self.restarts >= DAILY_CAP:
            if not self.note:
                self._say("连接死局已超过 %d 秒，今天自动重启已达 %d 次上限，转为只报不动"
                          % (stuck, DAILY_CAP),
                          "Dead connection state for %ds; daily auto-restart cap (%d) reached, reporting only"
                          % (stuck, DAILY_CAP))
                self.note = "cap"
            return
        if now - self.last_restart < COOLDOWN:
            return
        name = pv.get("container") or ""
        if not name:
            return
        self._say("三项同时成立（入站 0・出站 %d＜8・本地高度 %d 已 %d 分钟不涨），二次确认通过，自动重启 Core 清空半开队列"
                  % (outb, self.h_val, int((now - self.h_ts) // 60)),
                  "All three conditions met (in 0, out %d<8, height %d stalled %d min), confirmed twice; restarting Core"
                  % (outb, self.h_val, int((now - self.h_ts) // 60)))
        code, out = core._run("docker restart %s" % name, timeout=180)
        self.last_restart = now
        self.restarts += 1
        self.restart_hist.append(now)
        self.bad_since = 0.0
        self.confirm_at = 0.0
        self.confirm_ok = False
        self.h_stall = False             # 重启后高度会重新开始动，等下一轮再判
        self.h_ts = now
        self.in0_since = 0.0
        self.in0_alerted = True          # 刚重启过，别马上重复提示
        self.note = ""
        _write_event({"ts": int(now), "kind": "restart", "ok": code == 0,
                      "out": (out or "")[-200:], "stuck": int(stuck)})
        archive("自动重启 Core · 清空半开握手队列", [
            "现象：连接死局 %d 秒（出站 %d / 入站 0，半开 %s 条），本地高度 %d 已 %d 分钟不涨"
            % (int(stuck), outb, syn if syn is not None else "?", self.h_val, int((now - self.h_ts) // 60)),
            "判定原因：高度停住 + 出入站同时枯竭，说明 Core 真的没在工作（不是单纯没人连进来）",
            "动作：docker restart 节点容器一次，清空半开队列，让 core 重新只连最可信的对端并重新登记地址",
            "动作结果：%s" % ("成功" if code == 0 else "失败 %s" % (out or "")[:80]),
            "复查：接下来 15 分钟内自动核对入站有没有回来"])
        if code == 0:
            self.heal = {"ts": now, "what": "重启 Core 清空半开队列",
                         "why": "连接死局 + 本地高度停滞"}
        self._say("自动重启 Core 结果：%s" % ("成功" if code == 0 else "失败 %s" % (out or "")[:80]),
                  "Auto restart Core: %s" % ("OK" if code == 0 else "FAILED %s" % (out or "")[:80]))


class _UI(object):
    """主线程里的搬运工：把 worker 的消息写进 _guard.log，顺便把最新数字挂到窗口。"""

    def __init__(self, win, guard_log):
        self.win = win
        self.guard_log = guard_log
        self.timer = None

    def tick(self):
        msgs = []
        with _LOCK:
            if _MSGS:
                msgs = list(_MSGS)
                del _MSGS[:]
        for zh, en in msgs:
            try:
                self.guard_log(zh if not getattr(self.win, "_en", False) else en)
            except Exception:  # noqa: BLE001
                pass


def start(win, guard_log):
    """在主窗口启动时调用一次（幂等）。"""
    if QTimer is None or guard_log is None:
        return None
    if getattr(win, "_peerstorm_ui", None) is not None:
        return win._peerstorm_ui           # 已经起过
    _online_load()
    _Worker().start()
    ui = _UI(win, guard_log)
    t = QTimer(win)
    t.setInterval(5000)
    t.timeout.connect(ui.tick)
    t.start()
    ui.timer = t
    win._peerstorm_ui = ui
    try:
        guard_log("Peer 守护已启动：每 15 秒采一次连接，只在「入站 0 + 出站<8 + 高度 10 分钟不涨」三项同时成立时才重启 Core")
    except Exception:  # noqa: BLE001
        pass
    return ui


def snapshot():
    with _LOCK:
        return dict(_LAST)


if __name__ == "__main__":
    pv = core.peer_split()
    print("peer_split:", pv)
    print("syn/tw:", _node_syn((pv or {}).get("container") or ""))
