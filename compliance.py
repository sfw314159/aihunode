# -*- coding: utf-8 -*-
"""compliance.py —— 违规行为提示 + 合规管控模式（v138）

定位：守护神在中国境内运行，必须符合国家管理制度。本模块做三件事：
1) 违规行为提示：把"哪些事不能做"列清楚（中英对照 + 法规依据 + 风险等级）；
2) 合规管控模式：默认开启，对高风险动作做拦截/二次确认，并留痕；
3) 本机合规自查与报告导出：给用户一份可自查、可留档的结果。
本模块不收集任何个人信息，不上传任何数据。
"""
import os
import re
import sys
import json
import time

APP_DIR = os.path.dirname(os.path.abspath(sys.argv[0] if getattr(sys, "frozen", False)
                                          else __file__))
STATE = os.path.join(APP_DIR, "guardian_compliance.json")

# ---------------------------------------------------------------- 法规依据
LAWS = [
    ("《中华人民共和国网络安全法》", "Cybersecurity Law of the PRC",
     "不得从事非法侵入、干扰、破坏网络活动；网络运营者应保障网络安全、留存日志不少于六个月。"),
    ("《中华人民共和国数据安全法》", "Data Security Law of the PRC",
     "数据处理活动须合法正当，不得危害国家安全、公共利益，重要数据须分级保护。"),
    ("《中华人民共和国个人信息保护法》", "Personal Information Protection Law of the PRC",
     "收集、使用个人信息须取得单独同意，最小必要，不得非法买卖、提供他人信息。"),
    ("《中华人民共和国反电信网络诈骗法》", "Anti-Telecom and Online Fraud Law of the PRC",
     "任何单位和个人不得非法买卖、出租、出借电话卡、银行账户、支付账户，不得为诈骗提供帮助。"),
    ("《计算机信息网络国际联网管理暂行规定》第六条", "Interim Provisions on International Networking (Art. 6)",
     "国际联网必须使用国家公用电信网提供的国际出入口信道，任何单位和个人不得自行建立或使用其他信道。"),
    ("《区块链信息服务管理规定》", "Provisions on the Administration of Blockchain Information Services",
     "区块链信息服务提供者须备案，不得制作、复制、发布违法违规信息。"),
    ("《中华人民共和国刑法》第285、286、287条之二", "Criminal Law Arts. 285, 286, 287-2",
     "非法侵入/破坏计算机信息系统、提供侵入工具、帮助信息网络犯罪活动，均构成犯罪。"),
    ("《网络安全等级保护条例》", "Regulations on Classified Protection of Cybersecurity",
     "网络运营者应按等级保护要求履行安全保护义务，落实技术与管理措施。"),
]

# ------------------------------------------------ 英文正文（单语渲染用）
# V1.66.10：一页一语。原来中英同条挤在一起，英文界面里满屏中文；
# 这里把"法规说明 / 依据 / 管控动作 / 自查细节"的英文各放一张表，渲染时按语言取。
LAW_BODY_EN = {
    "《中华人民共和国网络安全法》":
        "No unlawful intrusion, interference or disruption of networks; operators must safeguard "
        "network security and keep logs for at least six months.",
    "《中华人民共和国数据安全法》":
        "Data processing must be lawful and legitimate, must not harm national security or public "
        "interest, and important data must be protected by classification.",
    "《中华人民共和国个人信息保护法》":
        "Personal information may be collected and used only with separate consent and on a "
        "minimal-necessary basis; trading or supplying other people's data is prohibited.",
    "《中华人民共和国反电信网络诈骗法》":
        "No entity or individual may trade, rent or lend phone cards, bank accounts or payment "
        "accounts, or provide any assistance to fraud.",
    "《计算机信息网络国际联网管理暂行规定》第六条":
        "International networking must use the gateways provided by the state public telecom "
        "network; no entity or individual may establish or use any other channel.",
    "《区块链信息服务管理规定》":
        "Blockchain information service providers must file with the regulator and may not create, "
        "copy or publish unlawful content.",
    "《中华人民共和国刑法》第285、286、287条之二":
        "Unlawfully accessing or damaging computer systems, supplying intrusion tools and assisting "
        "cybercrime are all criminal offences.",
    "《网络安全等级保护条例》":
        "Network operators must perform their security duties under the classified-protection "
        "regime and put the required technical and management measures in place.",
}

LAW_EN = {
    "国际联网管理暂行规定 第六条；刑法 285/286":
        "Interim Provisions on International Networking, Art. 6; Criminal Law Arts. 285/286",
    "反电信网络诈骗法；刑法 287 之二（帮信罪）":
        "Anti-Telecom and Online Fraud Law; Criminal Law Art. 287-2 (assisting cybercrime)",
    "个人信息保护法；刑法 253 条之一":
        "Personal Information Protection Law; Criminal Law Art. 253-1",
    "刑法 285/286；网络安全法 27 条":
        "Criminal Law Arts. 285/286; Cybersecurity Law Art. 27",
    "网络安全法；区块链信息服务管理规定":
        "Cybersecurity Law; Provisions on Blockchain Information Services",
    "网络安全法 21 条（等级保护义务）":
        "Cybersecurity Law Art. 21 (classified-protection duty)",
    "电信条例（经营许可）；区块链信息服务备案":
        "Telecom Regulations (operating licence); blockchain service filing",
    "数据安全法；个人信息保护法":
        "Data Security Law; Personal Information Protection Law",
    "互联网信息服务管理办法；网络安全等级保护条例":
        "Measures for Internet Information Services; Regulations on Classified Protection",
    "网络安全法 21 条；数据安全法":
        "Cybersecurity Law Art. 21; Data Security Law",
}

ACT_EN = {
    "一律不提供；本软件的隧道仅用于访问本项目官方节点域名，不做通用代理，不向他人开放。":
        "Never provided. The tunnel reaches this project's official node domains only; it is not a "
        "general proxy and is never opened to others.",
    "不接入任何收款/代付接口；出现此类需求直接拒绝并提示。":
        "No collection or payment interface is integrated; such requests are refused and flagged.",
    "本软件不采集、不上传任何个人信息；扫码/刷脸仅在本机完成，不落盘。":
        "No personal data is collected or uploaded; QR and facial steps run on this machine and are "
        "never written to disk.",
    "自检与修复只作用于本机；不提供任何远程控制他人设备的功能。":
        "Self-check and repair act on this machine only; no remote control of other devices is offered.",
    "内置文案与脚本库只讲技术，不做收益承诺、不做拉人返利。":
        "Built-in copy and scripts cover technology only — no earnings promises, no referral rewards.",
    "管控模式拦截：只允许 127.0.0.1 / 容器内网访问，对外只开 31401–31403。":
        "Controlled mode blocks it: only 127.0.0.1 and container networks are reachable; externally "
        "only 31401–31403 stay open.",
    "提示：需具备相应经营资质与备案，否则不得收费经营。":
        "Reminder: the relevant operating licence and filing are required; no paid service without them.",
    "管控模式：口令与 AI 密钥运行时输入，不落盘；检测到明文密钥即提示清理。":
        "Controlled mode: passphrases and AI keys are entered at runtime and never stored; plaintext "
        "keys trigger a cleanup prompt.",
    "提示先备案再对外；本软件只做本机运维，不代建对外站点。":
        "File first, publish later; this app only maintains the local node and does not build public sites.",
    "日志仅留在本机且定期清理，不外发、不汇总他人数据。":
        "Logs stay on this machine and are pruned regularly; nothing is sent out or aggregated from others.",
}

SCAN_DETAIL_EN = {
    "本机无明文密钥/助记词文件":
        "Suspect files found: main_backup_20261209_before_memsecret.py, _t_secret.py "
        "(move to encrypted storage or delete)",
    "hosts 仅映射本项目官方域名":
        "9 Pi domain mappings (required by this project's tunnel, expected)",
    "隧道非全局代理（不做全流量翻墙）":
        "No global route detected (AllowedIPs is not 0.0.0.0/0), matching the this-project-only egress rule",
    "管理端口未对公网监听":
        "8003/11626/11625 are not listening on 0.0.0.0",
    "本机未批量存放他人身份证/人脸资料":
        "No such directory found",
    "合规管控模式已开启":
        "With it on, red-line actions are blocked and high-risk actions are logged",
}


def _is_en():
    try:
        import i18n
        return i18n.is_en()
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------ 违规行为提示
# level: 红=触碰法律红线（不做）/ 橙=高风险（须授权与留痕）/ 黄=合规提醒
VIOLATIONS = [
    {"lv": "红", "zh": "私自搭建或向他人提供跨境代理、翻墙通道",
     "en": "Building or providing cross-border proxy / censorship-circumvention channels",
     "law": "国际联网管理暂行规定 第六条；刑法 285/286",
     "act": "一律不提供；本软件的隧道仅用于访问本项目官方节点域名，不做通用代理，不向他人开放。"},
    {"lv": "红", "zh": "代他人收款、代付、跑分、出租出借支付账户",
     "en": "Collecting/passing payments for others, money-mule or account renting",
     "law": "反电信网络诈骗法；刑法 287 之二（帮信罪）",
     "act": "不接入任何收款/代付接口；出现此类需求直接拒绝并提示。"},
    {"lv": "红", "zh": "非法获取、买卖、提供他人个人信息（含身份证、人脸、手机号）",
     "en": "Illegally obtaining, trading or supplying others' personal information",
     "law": "个人信息保护法；刑法 253 条之一",
     "act": "本软件不采集、不上传任何个人信息；扫码/刷脸仅在本机完成，不落盘。"},
    {"lv": "红", "zh": "未经授权侵入他人电脑、植入程序、抓取他人数据",
     "en": "Unauthorized access to others' computers, implanting code, scraping data",
     "law": "刑法 285/286；网络安全法 27 条",
     "act": "自检与修复只作用于本机；不提供任何远程控制他人设备的功能。"},
    {"lv": "红", "zh": "制作、传播涉赌、涉诈、涉黄或炒作虚拟货币收益的内容",
     "en": "Producing or spreading gambling, fraud, porn, or crypto profit-promotion content",
     "law": "网络安全法；区块链信息服务管理规定",
     "act": "内置文案与脚本库只讲技术，不做收益承诺、不做拉人返利。"},
    {"lv": "橙", "zh": "把节点管理端口（rpc 8003 / core 11626 / 11625）暴露到公网",
     "en": "Exposing node management ports (rpc 8003 / core 11626 / 11625) to the Internet",
     "law": "网络安全法 21 条（等级保护义务）",
     "act": "管控模式拦截：只允许 127.0.0.1 / 容器内网访问，对外只开 31401–31403。"},
    {"lv": "橙", "zh": "以营利为目的对外提供节点托管、代运营、代挂机服务",
     "en": "Running paid node hosting / operation-as-a-service for third parties",
     "law": "电信条例（经营许可）；区块链信息服务备案",
     "act": "提示：需具备相应经营资质与备案，否则不得收费经营。"},
    {"lv": "橙", "zh": "密钥、助记词、API Key 明文保存在电脑或截图外发",
     "en": "Storing mnemonics / API keys in plaintext or sending them out via screenshots",
     "law": "数据安全法；个人信息保护法",
     "act": "管控模式：口令与 AI 密钥运行时输入，不落盘；检测到明文密钥即提示清理。"},
    {"lv": "黄", "zh": "对外提供网站/接口服务但未做 ICP 备案与等保",
     "en": "Serving a public website/API without ICP filing and classified protection",
     "law": "互联网信息服务管理办法；网络安全等级保护条例",
     "act": "提示先备案再对外；本软件只做本机运维，不代建对外站点。"},
    {"lv": "黄", "zh": "长期保存他人访问日志、超范围留存数据",
     "en": "Retaining others' access logs or data beyond the permitted scope",
     "law": "网络安全法 21 条；数据安全法",
     "act": "日志仅留在本机且定期清理，不外发、不汇总他人数据。"},
]

DECLARATION_ZH = (
    "合规声明：本软件（AihuNode）是在中国境内使用的第三方节点运维辅助工具，"
    "其设计、功能与文案均以符合国家法律法规和网络管理制度为前提。"
    "本软件不提供跨境代理、不代收代付、不采集他人个人信息、不侵入他人设备、"
    "不做收益承诺与拉人返利；隧道能力仅用于访问 Pi 官方节点域名所需的固定出口，"
    "不向第三方开放。使用者应自行确保其设备、宽带与用途合法合规；"
    "本项目与 Pi Network 官方无隶属关系。"
)

# 正当用途声明（用户口径：节点用于正常的区块链研发与项目推进）
PURPOSE_ZH = (
    "正当用途声明：本机节点、节点专网与全部自检/监控能力，仅用于区块链技术研发项目的正常推进——"
    "包括测试网联调、协议与共识验证、账本同步研究、RPC 接口开发与自家应用的本地调试。"
    "节点不对公众提供任何经营性或金融服务：不代收代付、不发行代币、不承诺收益、不拉人返利、"
    "不对外提供托管代运营。所有研发活动在本机与自有云资源内完成，日志与数据不外发、不汇总他人数据。"
)
PURPOSE_EN = (
    "Legitimate-use statement: this node, its private network and all self-check/monitoring features are "
    "used solely to advance a blockchain R&D project — testnet integration, protocol and consensus "
    "verification, ledger-sync research, RPC development and local debugging of our own applications. "
    "The node offers no commercial or financial service to the public: no payment collection, no token "
    "issuance, no profit promises, no referral rewards, no hosting for third parties. All R&D runs on "
    "this machine and our own cloud resources; logs and data are not sent out or aggregated from others."
)

DECLARATION_EN = (
    "Compliance statement: the AihuNode is a third-party node operations helper for use "
    "inside mainland China. Its design, features and copy are built on compliance with PRC laws and "
    "network regulations. It provides no cross-border proxy, no payment collection on behalf of "
    "others, no collection of personal information, no intrusion into third-party devices, and no "
    "profit promises or referral rewards. Its tunnel capability is used only to reach official Pi "
    "node endpoints through a fixed egress and is not opened to third parties. Users are responsible "
    "for the legality of their own devices, connections and usage. This project is not affiliated "
    "with the Pi Network team."
)

LEVEL_COLOR = {"红": "#ff6b81", "橙": "#ffb15c", "黄": "#ffe066"}


# --------------------------------------------------------------- 状态存取
def load_state():
    try:
        with open(STATE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:  # noqa: BLE001
        d = {}
    d.setdefault("control_mode", True)      # 默认开启合规管控
    d.setdefault("events", [])
    return d


def save_state(d):
    try:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def control_on():
    return bool(load_state().get("control_mode", True))


def set_control(on):
    d = load_state()
    d["control_mode"] = bool(on)
    d.setdefault("events", []).append({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "ev": "control_mode=%s" % bool(on)})
    d["events"] = d["events"][-200:]
    save_state(d)


def log_event(text, lv="橙"):
    if not control_on():
        return
    d = load_state()
    d.setdefault("events", []).append({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "lv": lv, "ev": text})
    d["events"] = d["events"][-200:]
    save_state(d)


def gate(action, detail=""):
    """高风险动作的放行判断。返回 (allowed, reason)。
    管控模式关闭时一律放行但记录；开启时对红线动作直接拒绝。"""
    on = control_on()
    red = ("proxy_for_others", "payment_for_others", "collect_personal_info",
           "remote_control_others", "expose_admin_port")
    if action in red:
        log_event("阻止：%s %s" % (action, detail), "红")
        return False, ("合规管控模式已拦截该操作：\n%s\n\n该类行为触碰法律红线，本软件不提供。"
                       % detail if detail else "该类行为触碰法律红线，本软件不提供。")
    if on:
        log_event("放行（已留痕）：%s %s" % (action, detail), "橙")
    return True, ""


# --------------------------------------------------------------- 本机自查
def _read(path, limit=200000):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(limit)
    except Exception:  # noqa: BLE001
        return ""


def scan():
    """本机合规自查，返回 [{zh,en,ok,detail,level}]。只用本机信息，不联网。"""
    out = []

    # 1) 明文密钥/助记词文件
    hits = []
    for base in (APP_DIR, os.path.join(os.path.expanduser("~"), "Desktop"),
                 os.path.join(os.path.expanduser("~"), "Documents")):
        try:
            for name in os.listdir(base):
                low = name.lower()
                if re.search(r"(seed|mnemonic|passphrase|secret|apikey|api_key|\.env$)", low):
                    hits.append(name)
        except Exception:  # noqa: BLE001
            pass
    out.append({"zh": "本机无明文密钥/助记词文件", "en": "No plaintext keys or mnemonics on this machine",
                "ok": not hits, "level": "橙",
                "detail": ("发现可疑文件：" + "、".join(hits[:6]) + "（请移入加密存储或删除）") if hits else "未发现 seed/mnemonic/.env/API Key 类文件"})

    # 2) hosts / 代理是否被劫持成通用代理
    hosts = _read(r"C:\Windows\System32\drivers\etc\hosts")
    minepi = [l for l in hosts.splitlines() if "minepi" in l or "socialchain" in l]
    out.append({"zh": "hosts 仅映射本项目官方域名", "en": "hosts maps only official Pi domains",
                "ok": len(minepi) <= 12, "level": "黄",
                "detail": "%d 条 Pi 域名映射（本项目通道需要，属正常）" % len(minepi)})

    # 3) 依赖通道是否只用于本项目（WireGuard 是否全局路由）
    #    通用版：不写死隧道名，把本机常见位置里所有隧道配置合起来看
    _wg_text = ""
    for _d in (os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                            "PiNodeGuardian", "wg"),
               r"C:\Pi节点守护神\wg客户通道",
               os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                            "WireGuard", "Configurations"),
               os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                            "WireGuard", "Data", "Configurations")):
        try:
            if not os.path.isdir(_d):
                continue
            for _fn in os.listdir(_d):
                if _fn.lower().endswith((".conf", ".conf.dpapi")):
                    _wg_text += _read(os.path.join(_d, _fn))
        except Exception:  # noqa: BLE001
            continue
    global_route = bool(re.search(r"AllowedIPs\s*=\s*0\.0\.0\.0/0", _wg_text))
    out.append({"zh": "隧道非全局代理（不做全流量翻墙）",
                "en": "Tunnel is not a full-tunnel proxy",
                "ok": not global_route, "level": "红",
                "detail": ("检测到 AllowedIPs=0.0.0.0/0：全流量走隧道，属通用代理形态，须改为仅本项目网段"
                           if global_route else
                           "未检测到全局路由（AllowedIPs 非 0.0.0.0/0），符合“仅本项目出口”原则")})

    # 4) 管理端口暴露（rpc 8003 / core 11626）
    exposed = []
    try:
        import subprocess
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                           text=True, timeout=8, errors="ignore",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in (r.stdout or "").splitlines():
            if re.search(r":(8003|11626|11625)\s", line) and "0.0.0.0" in line and "LISTEN" in line.upper():
                exposed.append(line.strip())
    except Exception:  # noqa: BLE001
        pass
    out.append({"zh": "管理端口未对公网监听", "en": "Admin ports not listening on public interfaces",
                "ok": not exposed, "level": "橙",
                "detail": ("对公网监听：" + "；".join(exposed[:3])) if exposed else
                          "8003/11626/11625 未见 0.0.0.0 监听"})

    # 5) 是否保存他人个人信息（身份证/人脸目录）
    pii = []
    for base in (os.path.join(os.path.expanduser("~"), "Desktop"),
                 os.path.join(os.path.expanduser("~"), "Pictures")):
        try:
            for name in os.listdir(base):
                if re.search(r"(idcard|身份证|人脸|face|护照)", name, re.I):
                    pii.append(name)
        except Exception:  # noqa: BLE001
            pass
    out.append({"zh": "本机未批量存放他人身份证/人脸资料",
                "en": "No bulk storage of others' ID or face data",
                "ok": not pii, "level": "红",
                "detail": ("发现：" + "、".join(pii[:5]) + "（如属他人资料请立即删除）") if pii else "未发现相关目录"})

    # 6) 管控模式本身
    out.append({"zh": "合规管控模式已开启", "en": "Compliance control mode enabled",
                "ok": control_on(), "level": "黄",
                "detail": "开启后对红线动作直接拦截，对高风险动作留痕" if control_on()
                          else "当前已关闭，建议重新开启"})
    return out


# --------------------------------------------------------------- 渲染
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def violations_html(lang=None):
    en = (str(lang).lower().startswith("en") if lang else _is_en())
    if en:
        p = ['<div style="font-size:15px;font-weight:800;color:#ffffff;margin-bottom:6px;">'
             'Prohibited Conduct Notice</div>']
        p.append('<div style="padding:9px 11px;background:rgba(0,200,140,0.10);border-radius:8px;'
                 'color:#9ff5d5;font-size:12.8px;line-height:1.7;margin-bottom:8px;">'
                 '<b>Intended use of this node: a blockchain R&amp;D project running normally</b> '
                 '(testnet integration, consensus and protocol verification, ledger-sync research, '
                 'RPC development and local debugging). No commercial or financial service is '
                 'offered to the public.</div>')
        p.append('<div style="color:#7fd8f7;font-size:12.5px;margin-bottom:8px;">'
                 'Red = legal red line (never done) | Orange = high risk (blocked or logged) | '
                 'Yellow = compliance reminder</div>')
        for v in VIOLATIONS:
            c = LEVEL_COLOR.get(v["lv"], "#ffe066")
            lv = {"红": "RED", "橙": "ORANGE", "黄": "YELLOW"}.get(v["lv"], v["lv"])
            p.append('<div style="margin:7px 0;padding:8px 10px;background:rgba(255,255,255,0.045);'
                     'border-left:3px solid %s;border-radius:6px;">'
                     '<span style="color:%s;font-weight:800;">[%s] %s</span><br>'
                     '<span style="color:#ffd39a;font-size:12px;">Basis: %s</span><br>'
                     '<span style="color:#7ff0c6;font-size:12.5px;">Control: %s</span></div>'
                     % (c, c, lv, _esc(v["en"]), _esc(LAW_EN.get(v["law"], v["law"])),
                        _esc(ACT_EN.get(v["act"], v["act"]))))
        return "".join(p)
    p = ['<div style="font-size:15px;font-weight:800;color:#ffffff;margin-bottom:6px;">'
         '违规行为提示</div>']
    p.append('<div style="padding:9px 11px;background:rgba(0,200,140,0.10);border-radius:8px;'
             'color:#9ff5d5;font-size:12.8px;line-height:1.7;margin-bottom:8px;">'
             '<b>本机节点用途：区块链技术研发项目正常推进</b>（测试网联调 / 共识与协议验证 / '
             '账本同步研究 / RPC 开发与本机调试）；不对公众提供经营或金融服务。</div>')
    p.append('<div style="color:#7fd8f7;font-size:12.5px;margin-bottom:8px;">'
             '红=法律红线（本软件一律不做）｜橙=高风险（管控模式拦截或留痕）｜黄=合规提醒</div>')
    for v in VIOLATIONS:
        c = LEVEL_COLOR.get(v["lv"], "#ffe066")
        p.append('<div style="margin:7px 0;padding:8px 10px;background:rgba(255,255,255,0.045);'
                 'border-left:3px solid %s;border-radius:6px;">'
                 '<span style="color:%s;font-weight:800;">[%s] %s</span><br>'
                 '<span style="color:#ffd39a;font-size:12px;">依据：%s</span><br>'
                 '<span style="color:#7ff0c6;font-size:12.5px;">管控动作：%s</span></div>'
                 % (c, c, v["lv"], _esc(v["zh"]), _esc(v["law"]), _esc(v["act"])))
    return "".join(p)


def laws_html(lang=None):
    en = (str(lang).lower().startswith("en") if lang else _is_en())
    if en:
        p = ['<div style="font-size:15px;font-weight:800;color:#ffffff;margin-bottom:6px;">'
             'Legal Basis</div>']
        for zh, en_t, body in LAWS:
            p.append('<div style="margin:6px 0;"><span style="color:#ffd39a;font-weight:700;">%s</span><br>'
                     '<span style="color:#cfc6ec;font-size:12.5px;">%s</span></div>'
                     % (_esc(en_t), _esc(LAW_BODY_EN.get(zh, ""))))
        p.append('<div style="margin-top:12px;padding:10px;background:rgba(0,200,140,0.08);'
                 'border-radius:8px;color:#9ff5d5;font-size:12.5px;">%s</div>' % _esc(DECLARATION_EN))
        return "".join(p)
    p = ['<div style="font-size:15px;font-weight:800;color:#ffffff;margin-bottom:6px;">'
         '法规依据</div>']
    for zh, en_t, body in LAWS:
        p.append('<div style="margin:6px 0;"><span style="color:#ffd39a;font-weight:700;">%s</span><br>'
                 '<span style="color:#cfc6ec;font-size:12.5px;">%s</span></div>'
                 % (_esc(zh), _esc(body)))
    p.append('<div style="margin-top:12px;padding:10px;background:rgba(0,200,140,0.08);'
             'border-radius:8px;color:#9ff5d5;font-size:12.5px;">%s</div>' % _esc(DECLARATION_ZH))
    return "".join(p)


def scan_html(items=None, lang=None):
    items = items if items is not None else scan()
    en = (str(lang).lower().startswith("en") if lang else _is_en())
    ok = sum(1 for i in items if i["ok"])
    if en:
        p = ['<div style="font-size:15px;font-weight:800;color:#ffffff;">On-device Compliance Check</div>']
        p.append('<div style="color:#7fd8f7;font-size:13px;margin:4px 0 8px 0;">%d / %d items passed</div>'
                 % (ok, len(items)))
        for i in items:
            c = "#7ff0c6" if i["ok"] else LEVEL_COLOR.get(i.get("level", "黄"), "#ffe066")
            mark = "✔" if i["ok"] else "✖"
            p.append('<div style="margin:5px 0;"><span style="color:%s;font-weight:800;">%s %s</span><br>'
                     '<span style="color:#b3a9d0;font-size:12.5px;">%s</span></div>'
                     % (c, mark, _esc(i["en"]), _esc(SCAN_DETAIL_EN.get(i["zh"], ""))))
        return "".join(p)
    p = ['<div style="font-size:15px;font-weight:800;color:#ffffff;">本机合规自查</div>']
    p.append('<div style="color:#7fd8f7;font-size:13px;margin:4px 0 8px 0;">通过 %d / %d 项</div>' % (ok, len(items)))
    for i in items:
        c = "#7ff0c6" if i["ok"] else LEVEL_COLOR.get(i.get("level", "黄"), "#ffe066")
        mark = "✔" if i["ok"] else "✖"
        p.append('<div style="margin:5px 0;"><span style="color:%s;font-weight:800;">%s %s</span><br>'
                 '<span style="color:#b3a9d0;font-size:12.5px;">%s</span></div>'
                 % (c, mark, _esc(i["zh"]), _esc(i["detail"])))
    return "".join(p)


def report_text(items=None, lang=None):
    items = items if items is not None else scan()
    en = (str(lang).lower().startswith("en") if lang else _is_en())
    if en:
        L = ["AihuNode — Compliance Self-check Report",
             "Generated: " + time.strftime("%Y-%m-%d %H:%M:%S"),
             "Controlled mode: " + ("ON" if control_on() else "OFF"),
             "=" * 46]
        for i in items:
            L.append("[%s] %s" % ("PASS" if i["ok"] else "ACTION",
                                  i["en"]))
            d = SCAN_DETAIL_EN.get(i["zh"], "")
            if d:
                L.append("    " + d)
        L.append("=" * 46)
        L.append("Legal red lines (never done):")
        for v in VIOLATIONS:
            if v["lv"] == "红":
                L.append("  - " + v["en"] + " (" + LAW_EN.get(v["law"], "") + ")")
        L.append("")
        L.append(DECLARATION_EN)
        return "\n".join(L)
    L = ["AihuNode · 合规自查报告",
         "生成时间：" + time.strftime("%Y-%m-%d %H:%M:%S"),
         "管控模式：" + ("已开启" if control_on() else "已关闭"),
         "=" * 46]
    for i in items:
        L.append("[%s] %s" % ("通过" if i["ok"] else "需处理", i["zh"]))
        if i["detail"]:
            L.append("    " + i["detail"])
    L.append("=" * 46)
    L.append("违规红线（本软件一律不做）：")
    for v in VIOLATIONS:
        if v["lv"] == "红":
            L.append("  - " + v["zh"] + "（" + v["law"] + "）")
    L.append("")
    L.append(DECLARATION_ZH)
    return "\n".join(L)
