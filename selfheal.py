# -*- coding: utf-8 -*-
"""AihuNode 自检 · 自修复模块（v154）

为什么单独一个模块：
  1) core.py 已经 4000 多行，自检是"一组独立职责"，混在里面不好维护；
  2) 自检要能被人单独调用（命令行、托盘按钮、定时器），单独文件最省事；
  3) 修复动作要一眼看全（下面 REPAIRS），出了问题好排查。

原则（很重要）：
  * 只碰两处 —— hosts 里 Pi 域名的解析、节点容器内 core 的存档配置；
  * 不碰防火墙、不动 WireGuard 隧道、不改注册表、不卸载/安装任何软件；
  * 修之前先判活，修完再复测；修不了就只报，不乱改；
  * 全球自适应：先用系统 DNS 真解析，能用就不写 hosts（海外即插即用），
    解析出来的 IP 打不通才钉"实测能通"的候选 IP（国内被掐的情况）。

命令行自检：  python selfheal.py
"""

import io
import json
import os
import socket
import time

import core
import i18n

_ok_status = core._ok_status

# ---------------- 常量 ----------------
PI_ARCHIVE_GOOD = "https://testnet2-history.sfo2.digitaloceanspaces.com/{0}"
PI_ARCHIVE_BAD = "https://history.testnet2.minepi.com/{0}"
CORE_CFG = "/opt/stellar/core/etc/stellar-core.cfg"

# 三页依赖的域名（label, host, 候选 IP）
WEB_PROBES = [
    ("Pi 应用 / 应用工作室", "app-cdn.minepi.com", "13.35.202.7"),
    ("Pi 接口", "api.minepi.com", "34.149.10.176"),
    ("发现 SoloHost 应用", "solohost-g0ufhf55t0rytyxq.piappengine.com", "136.68.158.210"),
]

# 自动修复白名单（这里没有的，一律只报不改）
REPAIRS = ("hosts", "archive", "pgvolume")

# v167：两个"容器建不出来"的通用坑（与具体某台机器无关，属于 Pi Desktop 自身的设计缺陷）
DC_PATH = os.path.join(os.environ.get("APPDATA", ""), "Pi Network", "docker-compose.json")
DOCKER_SETTINGS = os.path.join(os.environ.get("APPDATA", ""), "Docker", "settings-store.json")


# ---------------- 单语名字 ----------------
_NAMES_EN = {
    "hosts 映射": "hosts mapping",
    "节点端口": "Node ports",
    "Docker 引擎": "Docker engine",
    "节点容器": "Node container",
    "数据库卷": "Database volumes",
    "Docker 共享目录": "Docker shared folders",
    "数据库初始化": "Database init",
    "core 同步": "Core sync",
    "连接容量": "Connection capacity",
    "core 存档地址": "Core archive address",
    "WireGuard 隧道": "WireGuard tunnel",
    "Pi 应用 / 应用工作室": "Pi apps / App Studio",
    "Pi 接口": "Pi API",
    "发现 SoloHost 应用": "SoloHost app discovery",
}


def _detail_en(s):
    try:
        v = core.en_text(s)
        if v and v.strip():
            return v
    except Exception:  # noqa: BLE001
        pass
    return s


def _is_en():
    try:
        return bool(i18n.is_en())
    except Exception:  # noqa: BLE001
        return False


def _n(name):
    return _NAMES_EN.get(name, name) if _is_en() else name


# ---------------- 工具 ----------------
def _core_cfg_read(container="testnet2"):
    try:
        _c, out = core._run('docker exec %s cat %s' % (container, CORE_CFG), timeout=15)
        return out or ""
    except Exception:  # noqa: BLE001
        return ""


def _probe_any(host, cands, timeout=8.0):
    """给一组候选 IP，返回第一个 443 真通（HTTP 200~399）的 IP。"""
    for ip in cands:
        try:
            status, ms, _b, err = core._tls_get(ip, host, "/", host, timeout)
        except Exception:  # noqa: BLE001
            continue
        if not err and _ok_status(status):
            return ip, status, ms
    return "", 0, 0


def _resolve_eff(host):
    """按"程序实际能看到的结果"解析（会读 hosts），只留公网 IPv4。"""
    ips = []
    try:
        for r in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM):
            ip = r[4][0]
            if ip not in ips and core._is_public_v4(ip):
                ips.append(ip)
    except Exception:  # noqa: BLE001
        pass
    return ips


def _eff_ok(host, tries=2):
    """端到端：解析（含 hosts）→ 443 实打，通不通。

    v167：失败隔 0.8 秒重试一次。隧道是 UDP，偶发丢包很常见，
    单次超时就直接判"全部不通"，会把好状态误报成红，分数就跟着跳。
    """
    for _a in range(max(1, tries)):
        for ip in _resolve_eff(host):
            try:
                status, _ms, _b, err = core._tls_get(ip, host, "/", host, 6.0)
            except Exception:  # noqa: BLE001
                continue
            if not err and _ok_status(status):
                return True
        if _a + 1 < tries:
            time.sleep(0.8)
    return False


# ---------------- 修复动作 ----------------
def repair_hosts():
    """按当前网络重新判定，并写 hosts。返回 (ok, msg)。"""
    return core.ensure_hosts_pins()


def repair_archive(container="testnet2", restart=False):
    # V1.66.27：默认不再自动重启 core。重启一次 = peer 表清零 + 入站归零，
    # 恢复要 20~60 分钟；而自检每 40 秒跑一轮，一重启就陷入"永远恢复不了"的死循环。
    """把 core 的存档地址换成实测可达的 pi-do CDN，并设 CATCHUP_RECENT=0。

    只改容器内这一份 stellar-core.cfg，第一次改之前留 .bak-arch。
    这是"容器重建后节点又卡 Catching up"的根治点。
    """
    txt = _core_cfg_read(container)
    if not txt:
        return False, "读不到容器内 core 配置"
    need_url = PI_ARCHIVE_BAD in txt
    # V1.66.27：只补"缺失"的键，绝不改写用户手设的 CATCHUP_RECENT。
    # 之前写成"不是 0 就改成 0"，等于把用户为了追块设的 1000 每 40 秒抹掉一次。
    need_catch = "CATCHUP_RECENT" not in txt
    if not (need_url or need_catch):
        return True, "已是可用存档地址"
    body = []
    body.append("test -f %s.bak-arch || cp %s %s.bak-arch" % (CORE_CFG, CORE_CFG, CORE_CFG))
    if need_url:
        body.append("sed -i 's#%s#%s#g' %s" % (PI_ARCHIVE_BAD, PI_ARCHIVE_GOOD, CORE_CFG))
    if need_catch:
        body.append("echo 'CATCHUP_RECENT=0' >> %s" % CORE_CFG)
    try:
        core._run('docker exec -u 0 %s sh -c "%s"' % (container, ";".join(body)), timeout=40)
    except Exception as e:  # noqa: BLE001
        return False, "改配置失败：%s" % str(e)[:80]
    if restart:
        try:
            core._run('docker exec %s supervisorctl restart stellar-core' % container, timeout=60)
        except Exception:  # noqa: BLE001
            pass
    what = []
    if need_url:
        what.append("存档地址")
    if need_catch:
        what.append("CATCHUP_RECENT=0")
    return True, "已修补：" + "、".join(what)


# ---------------- 检查项 ----------------
def _check_hosts(add, fix, fixed):
    try:
        txt = io.open(core.HOSTS_PATH, "r", encoding="utf-8", errors="ignore").read()
    except Exception as e:  # noqa: BLE001
        add("hosts", "hosts 映射", False, "读不到 hosts：%s" % e)
        return
    bad = [d for d in core.PI_DOMAINS if ("127.0.0.1 " + d) in txt]
    pinned = []
    for _ln in txt.splitlines():
        _s = _ln.strip()
        if _s and not _s.startswith("#"):
            _p = _s.split()
            if len(_p) >= 2 and _p[1] in core.PI_DOMAINS and _p[0].count(".") == 3:
                pinned.append((_p[0], _p[1]))
    dead = []
    for _ip, _h in pinned:
        _st, _ms, _b, _err = core._tls_get(_ip, _h, "/", _h, 6.0)
        if _err or not _ok_status(_st):
            dead.append((_ip, _h))
    # 端到端：Pi Desktop 实际会走的解析链，必须真能连上（hosts 空着也算不合格）
    eff_bad = [h for _lb, h, _fb in WEB_PROBES if not _eff_ok(h)]
    if bad or dead or eff_bad:
        detail = []
        if bad:
            detail.append("被 127.0.0.1 屏蔽 %d 个" % len(bad))
        if dead:
            detail.append("钉的 IP 已失效 %d 条" % len(dead))
        if eff_bad:
            detail.append("按当前解析连不上 %s" % "、".join(eff_bad))
        d_txt = "，".join(detail)
        if fix:
            ok, msg = repair_hosts()
            if ok:
                fixed.append("hosts 已按当前网络重新判定")
            add("hosts", "hosts 映射", ok, d_txt + (" → " + msg if ok else "；修复失败：" + msg))
        else:
            add("hosts", "hosts 映射", False, d_txt)
    else:
        add("hosts", "hosts 映射", True,
            ("钉了 %d 条且都通" % len(pinned)) if pinned else "系统解析直连可用，未钉 hosts")


def _check_ports(add, fix, fixed):
    try:
        listening = set(core._listening_ports())
        lack = [p for p in range(31400, 31410) if p not in listening]
        add("ports", "节点端口", not lack,
            "10/10 在听" if not lack else "缺 %s" % ",".join(str(x) for x in lack))
    except Exception as e:  # noqa: BLE001
        add("ports", "节点端口", False, str(e)[:80])


def _check_docker(add, fix, fixed):
    try:
        code, out = core._run('"%s" version --format "{{.Server.Version}}"' % core._docker_exe(),
                              timeout=15)
        okd = bool((out or "").strip()) and code == 0
        add("docker", "Docker 引擎", okd, (out or "").strip()[:40] or "无输出")
    except Exception as e:  # noqa: BLE001
        add("docker", "Docker 引擎", False, str(e)[:80])


def _check_container(add, fix, fixed):
    name = "testnet2"
    try:
        name = core._node_container() or "testnet2"
        code, out = core._run('docker ps --format "{{.Names}} {{.Status}}"', timeout=15)
        add("container", "节点容器", name in (out or ""),
            (out or "").strip().replace("\n", " | ")[:80])
    except Exception as e:  # noqa: BLE001
        add("container", "节点容器", False, str(e)[:80])
    return name


def _docker_out(*args, timeout=20):
    """跑一条 docker 命令，只回 (返回码, 全文)。"""
    try:
        return core._run('docker ' + " ".join(args), timeout=timeout)
    except Exception:  # noqa: BLE001
        return 1, ""


def _compose_cfg():
    try:
        with io.open(DC_PATH, "r", encoding="utf-8", errors="ignore") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def _external_volumes():
    """Pi Desktop 启动配置里声明成 external 的卷 —— 缺了它，容器根本建不出来。"""
    names = []
    for vname, v in (_compose_cfg().get("volumes") or {}).items():
        if isinstance(v, dict) and v.get("external"):
            names.append(v.get("name") or vname)
        elif v == "external":
            names.append(vname)
    return names


def _volume_exists(name):
    _c, out = _docker_out('volume ls --format "{{.Name}}"', timeout=20)
    return any(l.strip() == name for l in (out or "").splitlines())


def _check_pgvolume(add, fix, fixed):
    """坑一：数据库卷被删后，Pi Desktop 的节点开关照样是"已打开"，
    但它建容器时找不到这个"必须已经存在"的卷，于是静默失败 ——
    界面表现就是"开关开着、本机尚未运行区块链、Docker 里一个容器都没有"。"""
    ext = _external_volumes()
    if not ext:
        add("pgvolume", "数据库卷", True, "启动配置里没有外部卷约束")
        return
    missing = [n for n in ext if not _volume_exists(n)]
    if not missing:
        add("pgvolume", "数据库卷", True, "外部卷齐全：" + "、".join(ext))
        return
    msg = "缺 %s（节点开关是开的，但容器建不出来）" % "、".join(missing)
    if fix:
        made = []
        for n in missing:
            code, _o = _docker_out('volume create "%s"' % n, timeout=30)
            if code == 0:
                made.append(n)
        if made:
            fixed.append("补建数据库卷 " + "、".join(made) + "（随后需在 Pi Desktop 重新开关一次节点）")
            add("pgvolume", "数据库卷", True,
                msg + " → 已补建空卷；回到 Pi Desktop 关一次再开一次节点即可")
            return
    add("pgvolume", "数据库卷", False,
        msg + " → 处理办法：先在 Docker 里补建同名的空卷，再重新开关节点")


def _check_share(add, fix, fixed):
    """坑二：Docker Desktop 只允许把"文件共享白名单"里的目录挂进容器。
    挂白名单以外的目录时 docker run 会一直卡住不返回，看着像死机/无响应。"""
    need = []
    for svc in (_compose_cfg().get("services") or {}).values():
        for v in svc.get("volumes") or []:
            parts = str(v).split(":")
            if not parts:
                continue
            host = parts[0]
            # Windows 路径形如 "C:\\...\\stellar:/opt/stellar"，第一个冒号属于盘符
            if len(host) == 1 and len(parts) >= 2:
                host = host + ":" + parts[1]
            if os.path.isabs(host) and len(host) > 3:
                need.append(os.path.normcase(os.path.normpath(host)))
    if not need:
        add("share", "Docker 共享目录", True, "节点没有用到本机目录挂载")
        return
    try:
        with io.open(DOCKER_SETTINGS, "r", encoding="utf-8", errors="ignore") as f:
            st = json.load(f)
        shared = [os.path.normcase(os.path.normpath(p))
                  for p in (st.get("FilesharingDirectories") or [])]
    except Exception:  # noqa: BLE001
        add("share", "Docker 共享目录", True, "读不到 Docker 设置文件，跳过")
        return
    lack = [p for p in need if p not in shared]
    if not lack:
        add("share", "Docker 共享目录", True, "节点用到的 %d 个目录都在共享白名单里" % len(need))
    else:
        add("share", "Docker 共享目录", False,
            "白名单缺 %s —— 缺了目录，建容器会一直卡住；" % "、".join(os.path.basename(p) for p in lack)
            + "处理办法：Docker Desktop → Settings → Resources → File sharing 里补上这几个目录")


def _check_pginit(add, fix, fixed, name):
    """坑三：官方镜像把"空的数据库目录"误判成"数据库损坏"，
    于是循环清空、退出（日志反复出现 invalid postgres state），容器刚建就 Exited(1)。"""
    code, out = _docker_out('logs --tail 200 "%s"' % name, timeout=25)
    if code != 0 or not out:
        return  # 容器不在时不做这一项，避免误报
    if "invalid postgres state, clearing stellar volume" in out:
        add("pginit", "数据库初始化", False,
            "镜像把空数据库误判成损坏（日志反复 invalid postgres state）；"
            "处理办法：清空该卷后按“空库初始化”方式重建一次，不要反复重启容器")
        return
    add("pginit", "数据库初始化", True, "初始化无异常")


def _check_core(add, fix, fixed, name):
    """V1.66.27：读不到状态 ≠ 故障。

    之前只要 /info 这一下没返回，就记成"core 同步(state=? ledger=?)"判失败，
    连续几轮失败就被当成"core 挂了"去修，一修就重启，重启就清空 peer —— 越修越坏。
    现在的口径：Synced! / Catching up / Connected 都算正常；读不到只算"待观察"。
    """
    try:
        info = core._core_info() or {}
        st = (info.get("state") or "").strip()
        low = st.lower()
        if not st:
            add("core", "core 同步", True, "暂时读不到状态（多在启动/重启后数秒内），下一轮再判")
            return
        ok = low.startswith("synced") or low.startswith("catching") or low.startswith("connect")
        add("core", "core 同步", ok, "state=%s ledger=%s" % (st, info.get("ledger", "?")))
    except Exception as e:  # noqa: BLE001
        add("core", "core 同步", True, "查询异常（%s），按待观察处理，不判故障" % str(e)[:60])


NORMAL_OUT_MIN = 8      # 官方默认 TARGET_PEER_CONNECTIONS = 8
NORMAL_IN_MIN = 1
NORMAL_TOTAL_MIN = 10   # 正常样子：peer > 9


def _check_conns(add, fix, fixed, name):
    """V1.66.27 连接容量：只读，绝不重启 core。

    官方默认值下的"正常样子"：出站 >=8、入站 >=1、合计 >=10（peer > 9）。
    为什么只读不修：入站是别人主动连我们，重启一次 peer 表清零，
    入站要等 10~60 分钟才被网络重新发现 —— 越"修"越坏。
    """
    try:
        p = core._core_peers(name) if name else None
    except Exception as e:  # noqa: BLE001
        add("conns", "连接容量", True, "读不到 /peers（%s），下一轮再判" % str(e)[:50])
        return
    if not p:
        add("conns", "连接容量", True, "读不到 /peers（容器可能正在启动），下一轮再判")
        return
    outb = int(p.get("outb") or 0)
    inb = int(p.get("inb") or 0)
    total = outb + inb
    ok = (outb >= NORMAL_OUT_MIN) and (inb >= NORMAL_IN_MIN) and (total >= NORMAL_TOTAL_MIN)
    detail = "出站 %d / 入站 %d（合计 %d）" % (outb, inb, total)
    if ok:
        add("conns", "连接容量", True, detail)
        return
    tip = []
    if outb < NORMAL_OUT_MIN:
        tip.append("出站低于 8，多等几分钟会自己补回")
    if inb < NORMAL_IN_MIN:
        tip.append("入站为 0 常见于 core 刚重启，等 10~60 分钟被网络重新发现即可")
    add("conns", "连接容量", False,
        detail + "；" + "，".join(tip) + "（本项只提示，不自动重启 core、不改配置）")


def _check_archive(add, fix, fixed, name):
    try:
        cfg = _core_cfg_read(name)
        if not cfg:
            add("archive", "core 存档地址", False, "读不到配置")
            return
        good = (PI_ARCHIVE_BAD not in cfg) and ("CATCHUP_RECENT=0" in cfg)
        if good:
            add("archive", "core 存档地址", True, "pi-do CDN + CATCHUP_RECENT=0")
        elif fix:
            ok, msg = repair_archive(name)
            if ok:
                fixed.append("core 存档地址：" + msg)
            add("archive", "core 存档地址", ok, msg)
        else:
            add("archive", "core 存档地址", False, "仍是不可达的 validator 地址")
    except Exception as e:  # noqa: BLE001
        add("archive", "core 存档地址", False, str(e)[:80])


def _check_web(add, fix, fixed, pinned, quick=True):
    for label, host, fb in WEB_PROBES:
        try:
            mine = [ip for ip, h in pinned if h == host]
            cands = mine or (core._dns_lookup(host, timeout=6.0) + [fb])
            ip, status, ms = _probe_any(host, cands, 8.0 if quick else 12.0)
            add("web_" + host, label, bool(ip),
                ("HTTP %d / %dms @%s" % (status, ms, ip)) if ip else "全部不通")
        except Exception as e:  # noqa: BLE001
            add("web_" + host, label, False, str(e)[:80])


def _check_tunnel(add, fix, fixed):
    try:
        w = core.wg_status() or {}
        hs = w.get("handshake_s")
        okw = bool(w.get("iface_up")) and (hs is None or hs < 300)
        add("tunnel", "WireGuard 隧道", okw,
            ("接口在，握手 %s 秒前" % hs) if hs is not None else ("接口在" if okw else w.get("err", "")))
    except Exception as e:  # noqa: BLE001
        add("tunnel", "WireGuard 隧道", False, str(e)[:80])


# ---------------- 主入口 ----------------
def run(fix=True, quick=True):
    """跑一遍自检。返回 {"items":[{k,name,ok,detail}], "ok":bool, "fixed":[...], "ts":...}

    V1.66.31：通道归属为「旁路」（别人的隧道已经在跑）时，一律只读——
    不修 hosts、不碰 compose、不动容器，只出结论。
    """
    items = []
    fixed = []

    def add(k, name, ok, detail=""):
        items.append({"k": k, "name": _n(name), "ok": bool(ok), "detail": detail})

    t0 = time.time()
    try:
        _ro = bool(core.channel_readonly())
    except Exception:  # noqa: BLE001
        _ro = False
    if _ro:
        fix = False

    _check_hosts(add, fix, fixed)
    _check_ports(add, fix, fixed)
    _check_docker(add, fix, fixed)
    name = _check_container(add, fix, fixed)
    _check_pgvolume(add, fix, fixed)
    _check_share(add, fix, fixed)
    _check_pginit(add, fix, fixed, name)
    _check_core(add, fix, fixed, name)
    _check_conns(add, fix, fixed, name)
    _check_archive(add, fix, fixed, name)
    pinned = []
    try:
        txt = io.open(core.HOSTS_PATH, "r", encoding="utf-8", errors="ignore").read()
        for _ln in txt.splitlines():
            _s = _ln.strip()
            if _s and not _s.startswith("#"):
                _p = _s.split()
                if len(_p) >= 2 and _p[1] in core.PI_DOMAINS:
                    pinned.append((_p[0], _p[1]))
    except Exception:  # noqa: BLE001
        pass
    _check_web(add, fix, fixed, pinned, quick=quick)
    _check_tunnel(add, fix, fixed)
    if _ro:
        add("readonly", "只读模式",
            True,
            "旁路模式：本机隧道由他人建设，本次自检只读，未修改 hosts / compose / 容器")

    bad = [i for i in items if not i["ok"]]
    return {"items": items, "ok": not bad, "fixed": fixed,
            "bad": bad, "secs": round(time.time() - t0, 1), "ts": int(time.time())}


def summary(r):
    """一句话结论，给日志/界面用。"""
    bad = r.get("bad") or []
    _en = _is_en()
    if _en:
        head = ("Self-check passed (%d items, %ss)"
                % (len(r.get("items", [])), r.get("secs", "?"))
                if not bad else
                "Self-check found %d issue(s): %s"
                % (len(bad), ", ".join("%s (%s)" % (i["name"], _detail_en(i["detail"]))
                                       for i in bad)))
        if r.get("fixed"):
            head += "; auto-fixed: " + ", ".join(r["fixed"])
        return head
    head = ("自检通过（%d 项，%ss）" % (len(r.get("items", [])), r.get("secs", "?"))
            if not bad else
            "自检有问题 %d 项：%s" % (len(bad), "、".join("%s(%s)" % (i["name"], i["detail"])
                                                      for i in bad)))
    if r.get("fixed"):
        head += "；已自动修复：" + "、".join(r["fixed"])
    return head


if __name__ == "__main__":
    rep = run(fix=True, quick=False)
    for it in rep["items"]:
        print(("  [ OK ] " if it["ok"] else "  [FAIL] ") + it["name"] + "  " + it["detail"])
    print(summary(rep))
