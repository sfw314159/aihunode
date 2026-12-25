# -*- coding: utf-8 -*-
"""通用版隐私自检（V1.66.38 起，每次打包前必跑）

用户口径：通用版里一定不要包含 IP 地址、私人的任何信息。
本脚本把这条做成可执行的检查，不再靠人工看一眼：

1. 扫源码：只扫会被打进 exe 的模块（main.py 及其直接/间接导入的本地模块），
   命中的是「注释 / docstring / 界面文案」里的真实地址，这种字符串会随 .pyc
   一起进 exe，肉眼看界面看不出来。
2. 扫产物：扫打包 stage 目录里的文本类文件（md/txt/ps1/json/ini/conf）。

判定规则：
- 任何 IPv4 都算可疑，除非在 ALLOW 白名单里（文档举例用的保留网段、公开官方地址）。
- 真实主机、UUID、口令关键词一律算命中。
"""
import os
import re
import sys

# 会被打进 exe 的模块（main.py 直接 import 的本地模块）
MODULES = [
    "main.py", "core.py", "selfheal.py", "manual.py", "standard.py", "wgsetup.py",
    "i18n.py", "chain.py", "ai.py", "eco.py", "nodes.py", "login_scan.py",
    "localacct.py", "acctinfo.py", "uptime.py", "powerguard.py", "culture.py",
    "ui_v137.py", "compliance.py", "stats.py", "cfgpath.py", "alerts.py",
]

# 文档/示例里允许出现的地址。原则：只放「Pi 官方域名解析出的公开 IP、公共 DNS、
# 保留网段示例」。任何属于个人的服务器 / 家宽 / 专网地址一律不放进来。
ALLOW = {
    # 保留 / 本机
    "0.0.0.0", "127.0.0.1", "255.255.255.255", "255.255.255.0", "255.255.0.0",
    "10.0.0.0", "10.0.0.1", "10.0.0.2", "10.8.0.1", "100.64.0.0",
    "172.16.0.0", "172.31.0.0", "192.168.0.0", "192.168.1.1",
    "192.168.1.4", "192.168.1.66", "192.168.65.254",
    "203.0.113.45",          # norm_host / ext_host 注释里的示例（保留文档网段）
    # 公共 DNS
    "1.0.0.1", "1.1.1.1", "8.8.8.8", "8.8.4.4", "9.9.9.9",
    "114.114.114.114", "223.5.5.5", "119.29.29.29",
    # Pi 官方域名（公开解析结果，程序绕 DNS 污染时直接用）
    "13.35.202.7", "13.35.202.115",
    "34.149.10.176", "34.96.80.247", "34.120.0.147",
    "136.68.158.210", "141.193.213.20", "141.193.213.21",
    "104.18.42.227", "172.64.145.29",
    "199.59.149.204",        # 文档里举例的「被投毒应答」
    "165.227.20.220", "138.197.223.140", "138.68.40.95",
    "146.190.142.113", "137.184.9.5", "137.184.237.179",
    "167.172.11.12",         # Pi 官方同步服务器
    # 版本号形态（WSL 版本 2.3.24.0 会被 IP 正则误抓）
    "2.3.24.0",
}

# 必要的示例/架构说明网段（文档里成段讲的 RFC1918 说明）
ALLOW_CIDR = ("10.0.0.0", "100.64.0.0", "172.16.0.0", "192.168.0.0", "203.0.113.0")

# 一票否决的私人信息关键词（主机名、UUID、口令、自家专网段）
HARD = [
    "f37aaf72", "7633-4457",          # 本机 Pi 节点 UUID
    "Tgj68", "131419",                # 服务器口令片段
    "10.252.249",                     # 自家隧道内网
    "27.8.164.140", "43.161.225.58", "27.8.135.233", "118.25.175.1", "113.205.179.180",
]

IP_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
TEXT_EXT = (".md", ".txt", ".ps1", ".json", ".ini", ".conf", ".yml", ".yaml")


def scan_text(txt):
    """返回该文本里的可疑项列表。"""
    out = []
    for h in HARD:
        if h in txt:
            out.append("关键词:" + h)
    for m in IP_RE.finditer(txt):
        ip = m.group(1)
        if ip in ALLOW:
            continue
        if any(ip.startswith(c.rsplit(".", 1)[0]) for c in ALLOW_CIDR) and ip.endswith((".0", ".255")):
            continue
        out.append("IP:" + ip)
    return out


def scan_sources(root):
    hits = []
    for m in MODULES:
        p = os.path.join(root, m)
        if not os.path.exists(p):
            continue
        txt = open(p, encoding="utf-8", errors="ignore").read()
        for h in scan_text(txt):
            hits.append((m, h))
    return hits


def scan_stage(stage):
    hits = []
    for base, dirs, files in os.walk(stage):
        if os.path.basename(base) == "_internal":
            # 第三方库二进制与证书不在范围内（OID 里的点分数字全是误报）
            continue
        for name in files:
            if os.path.splitext(name)[1].lower() not in TEXT_EXT:
                continue
            p = os.path.join(base, name)
            try:
                txt = open(p, encoding="utf-8", errors="ignore").read()
            except Exception:
                continue
            for h in scan_text(txt):
                hits.append((os.path.relpath(p, stage), h))
    return hits


def main():
    root = os.path.dirname(os.path.abspath(__file__))
    stage = os.path.join(root, "release", "stage")
    bad = 0

    hits = scan_sources(root)
    print("== 源码扫描（%d 个模块）==" % len(MODULES))
    if hits:
        bad = 1
        for f, h in hits:
            print("  !!", f, "->", h)
    else:
        print("  通过：无私有 IP / UUID / 口令")

    stage_dirs = []
    if os.path.isdir(stage):
        stage_dirs = [d for d in os.listdir(stage) if d.startswith("AihuNode_")]
        if not stage_dirs:
            print("== 产物扫描 ==\n  跳过：stage 目录为空（还没打包）")
        for d in stage_dirs:
            h2 = scan_stage(os.path.join(stage, d))
            print("== 产物扫描：%s ==" % d)
            if h2:
                bad = 1
                for f, h in h2:
                    print("  !!", f, "->", h)
            else:
                print("  通过：文本类文件无可疑地址")
    else:
        print("== 产物扫描 ==\n  跳过：还没有 release/stage")

    print("\n结论：" + ("干净，可以发" if not bad else "有问题，先修再发"))
    return bad


if __name__ == "__main__":
    sys.exit(main())
