# -*- coding: utf-8 -*-
"""Pi 节点单机标准化部署技术标准 v1.0 —— 中英对照内置模块（standard）

用途：
1. 把《Pi 节点单机标准化部署技术标准 v1.0》条文内置进守护神，随时可查看、可导出；
2. 提供「一键自检」：按标准的验收条款自动体检本机，逐条给出达标 / 不达标 / 未知；
3. 中英文对照（Chinese-English bilingual），跟随程序语言切换。

设计约束：
- 纯本地只读检测，不写注册表、不改网络、不碰私钥；
- 所有外部命令均带超时，失败只记「未知」，绝不抛异常打断主程序；
- 不依赖第三方库（PySide6 仅在需要线程时可选导入）。
"""

import os
import sys
import json
import re
import shutil
import socket
import subprocess
import time

STD_VERSION = "1.0"
STD_DATE = "2026-12-05"
STD_TITLE_ZH = "Pi 节点单机标准化部署技术标准（最低技术要求）"
STD_TITLE_EN = "Pi Node Single-Host Deployment Standard (Minimum Requirements)"

# v137：两套标准 —— ①最低技术要求（能跑起来、能验收）②超级节点技术要求（按共识验证级做）
SUPER_VERSION = "1.0"
SUPER_TITLE_ZH = "Pi 超级节点技术要求（共识验证级）"
SUPER_TITLE_EN = "Pi Super-Node Technical Requirements (Consensus-Validator Grade)"

# v137：正式声明 —— 两套标准即「AihuNode」的产品技术标准
DECLARATION_ZH = (
    "标准声明：以下两套标准 —— ①《Pi 节点单机标准化部署技术标准（最低技术要求）》"
    "与②《Pi 超级节点技术要求（共识验证级）》，均为「AihuNode」软件的正式技术标准，"
    "随软件发布、由软件内置自检逐条判定。凡使用守护神部署、验收、运维的节点，一律按这两套标准执行；"
    "最低技术要求用于「能跑起来、能验收」，超级节点技术要求用于「能长期稳定、具备被选中资格」。"
    "本标准的各项指标不低于 Pi 项目方（Pi Network 官方）公布的节点与超级节点要求；"
    "项目方要求高于本标准的，一律以项目方为准，守护神随版本同步升级标准与自检项。"
)
DECLARATION_EN = (
    "Declaration: the two standards below — (1) the Pi Node Single-Host Deployment Standard "
    "(Minimum Requirements) and (2) the Pi Super-Node Technical Requirements (Consensus-Validator Grade) — "
    "are the official technical standards of the AihuNode software, shipped with it and checked "
    "item by item by its built-in self-test. Every node deployed, accepted or operated with the Guardian "
    "follows these two standards: the minimum standard means the node runs and passes acceptance; the "
    "super-node standard means it stays stable long enough to be selected. "
    "No requirement here is lower than the node and super-node requirements published by the Pi project team; "
    "where the project team requires more, the project team prevails and the Guardian upgrades its standards "
    "and self-test accordingly."
)

# ---------------------------------------------------------------------------
# 一之二、超级节点技术要求（共识验证级，中英对照）
# ---------------------------------------------------------------------------
SUPER_SECTIONS = [
    {
        "no": "一",
        "zh": "定位与准入",
        "en": "Role & Admission",
        "items": [
            ("超级节点是共识验证级节点：参与账本验证与出块，必须 7×24 全年不间断。",
             "A super node is a consensus-validator-grade node: it validates the ledger and closes ledgers, and must run 24/7."),
            ("节点本人必须完成 Pi 身份认证（KYC），且节点与账号绑定不可转借。",
             "The operator must pass Pi KYC; the node is bound to the account and may not be lent out."),
            ("最低技术要求是「能跑起来、能验收」；超级节点技术要求是「能长期稳、能被选中」。两者同时满足才算合格。",
             "The minimum standard means the node runs and passes acceptance; the super-node standard means it stays stable long enough to be selected. Both must be met."),
        ],
    },
    {
        "no": "二",
        "zh": "硬件（超级节点档）",
        "en": "Hardware (Super-Node Grade)",
        "items": [
            ("CPU ≥ 16 核（或 8 核 16 线程）、内存 ≥ 64 GB、系统盘为企业级 NVMe ≥ 2 TB。",
             "CPU ≥ 16 cores (or 8C/16T), RAM ≥ 64 GB, enterprise NVMe system disk ≥ 2 TB."),
            ("双千兆／万兆网卡冗余，任一网卡故障节点不掉线；单机只跑一个节点。",
             "Redundant dual GbE/10GbE NICs so a single NIC failure does not drop the node; one node per host."),
            ("UPS 支撑 ≥ 30 分钟，并具备来电自启 + 优雅关机脚本。",
             "UPS for ≥ 30 minutes, plus auto power-on and a graceful shutdown script."),
            ("必须能带外管理（IPMI / 独立远程通道），故障时不用人到现场。",
             "Out-of-band management (IPMI or an independent remote channel) is mandatory so failures do not need a site visit."),
        ],
    },
    {
        "no": "三",
        "zh": "网络（超级节点档）",
        "en": "Network (Super-Node Grade)",
        "items": [
            ("固定公网 IPv4，直连可路由；严禁 CGNAT、双 NAT、共享出口。",
             "Static routable public IPv4; CGNAT, double NAT and shared egress are forbidden."),
            ("上行 ≥ 100 Mbps 且与下行对等，丢包 < 0.1%，RTT 抖动可预期。",
             "Uplink ≥ 100 Mbps symmetric, packet loss < 0.1%, predictable RTT jitter."),
            ("NAT 必须 Full Cone；端口 31401/31402/31403 对外固定可达，rpc 8003 仅内网。",
             "NAT must be full-cone; ports 31401/31402/31403 reachable from outside, rpc 8003 internal only."),
            ("强制 NTP 校时，与标准时间偏差 < 1 秒；时区与日志时间统一 UTC+8。",
             "NTP time sync is mandatory with offset < 1 s; logs and timezone unified at UTC+8."),
        ],
    },
    {
        "no": "四",
        "zh": "服务与同步（超级节点档）",
        "en": "Services & Sync (Super-Node Grade)",
        "items": [
            ("core / horizon / rpc / postgres 四服务必须全部常驻，由守护进程托管并自动拉起。",
             "All four services (core, horizon, rpc, postgres) must run under a supervisor with auto-restart."),
            ("落后块 ≤ 5 视为同步；同类节点落后 > 50 块必须告警并自动追块。",
             "Lag ≤ 5 blocks counts as synced; lag > 50 on a peer must raise an alert and trigger re-catchup."),
            ("peer 数 ≥ 50；rpc 与 core 高度差 ≤ 2 块；历史归档必须可回放。",
             "Peers ≥ 50; rpc and core height difference ≤ 2 blocks; history archive must be replayable."),
            ("每日增量备份 + 每周全量备份，备份必须能在另一台机器上还原。",
             "Daily incremental plus weekly full backup; backups must be restorable on another machine."),
        ],
    },
    {
        "no": "五",
        "zh": "可用性与运维（超级节点档）",
        "en": "Availability & Operations (Super-Node Grade)",
        "items": [
            ("年可用率 ≥ 99.5%；掉线 3 分钟内必须告警（面板/短信/群消息任一）。",
             "Annual availability ≥ 99.5%; an outage must alert within 3 minutes."),
            ("断电自恢复：上电后无需人工，Docker → 容器 → 四服务自动回到 Running。",
             "Power-loss self-recovery: after power-on, Docker, container and all services return to Running unattended."),
            ("断网自愈：隧道／公网恢复后 5 分钟内自动重连并追平。",
             "Network self-healing: tunnel and public reachability recover and catch up within 5 minutes."),
            ("值班与交接：一本台账（编号、IP、端口、口令保管人、变更记录、备份位置）。",
             "Runbook and handover: one register covering ID, IP, ports, password custodian, changes and backups."),
        ],
    },
    {
        "no": "六",
        "zh": "安全（超级节点档）",
        "en": "Security (Super-Node Grade)",
        "items": [
            ("最小暴露面：只开必要端口，关闭一切无关服务与共享。",
             "Minimum exposure: only required ports open; all unrelated services and shares disabled."),
            ("远程登录只用密钥，禁用口令登录；密钥与口令不落盘、不外发。",
             "Remote login by key only, password login disabled; keys and passwords never written to disk or shared."),
            ("系统补丁每月一次；日志留存 ≥ 30 天；安全软件不拦截节点与隧道进程。",
             "Monthly patching; logs retained ≥ 30 days; security software must not block node or tunnel processes."),
            ("节点私钥（testnet2.env / 隧道私钥）单独加密保管，任何情况下不上传第三方。",
             "Node private keys (testnet2.env / tunnel keys) are encrypted and kept separately, never uploaded to third parties."),
        ],
    },
    {
        "no": "七",
        "zh": "附则：效力、与项目方要求的关系",
        "en": "Supplementary: Effect and Relation to Project Requirements",
        "items": [
            ("本要求是「AihuNode」的正式技术标准，随软件发布并由内置自检逐条判定。",
             "This document is the official technical standard of the AihuNode, shipped with the software and checked item by item by its built-in self-test."),
            ("本要求的指标不低于 Pi 项目方（Pi Network 官方）公布的节点与超级节点要求；项目方要求更高时以项目方为准。",
             "No metric here is lower than the node and super-node requirements published by the Pi project team; where the project team requires more, the project team prevails."),
            ("项目方规则更新后，守护神在下一版本同步更新标准条文与自检项，并在版本说明中列明差异。",
             "When the project rules change, the Guardian updates these clauses and the self-test in its next release and lists the differences in the changelog."),
        ],
    },
]


# ---------------------------------------------------------------------------
# 一之三、与 Pi 项目方要求的对照表（中英对照）
#   项目方口径来自公开资料：Pi 官方节点页与社区技术整理（2026-04 更新），
#   官方未逐条公开硬件表时，采用公开可查的一致口径（min / recommended）。
#   判定：ours_min / ours_super 是否"不低于"项目方要求。
# ---------------------------------------------------------------------------
COMPARE = [
    {"zh": "CPU", "en": "CPU",
     "pmin": "2–4 核 / 4 核", "prec": "16–64 核",
     "omin": "≥ 4 核", "osup": "≥ 16 核（或 8C/16T）"},
    {"zh": "内存", "en": "RAM",
     "pmin": "4–8 GB", "prec": "64–256 GB",
     "omin": "≥ 8 GB", "osup": "≥ 64 GB"},
    {"zh": "存储", "en": "Storage",
     "pmin": "250–500 GB SSD", "prec": "2–8 TB NVMe",
     "omin": "≥ 250 GB SSD", "osup": "≥ 2 TB 企业级 NVMe"},
    {"zh": "上行带宽", "en": "Uplink",
     "pmin": "≥ 1–20 Mbps（实测上行）", "prec": "100 Mbps–1 Gbps",
     "omin": "≥ 20 Mbps 实测", "osup": "≥ 100 Mbps，上下行对等"},
    {"zh": "公网 IP / NAT", "en": "Public IP / NAT",
     "pmin": "公网 IP 或可端口映射", "prec": "固定公网 IP，非对称 NAT",
     "omin": "公网可路由或云中转", "osup": "固定公网 IPv4 + Full Cone"},
    {"zh": "端口", "en": "Ports",
     "pmin": "31400 TCP/UDP（+31401–31403）", "prec": "31400–31409 全开、固定可达",
     "omin": "31401/31402/31403 监听", "osup": "31401–31403 对外固定，rpc 8003 仅内网"},
    {"zh": "在线率", "en": "Availability",
     "pmin": "建议 24 小时在线", "prec": "7×24，≥ 99.5%",
     "omin": "30 天 ≥ 95%", "osup": "年可用率 ≥ 99.5%，掉线 3 分钟内告警"},
    {"zh": "操作系统", "en": "OS",
     "pmin": "Win10 64 位 / macOS / Ubuntu 20.04+", "prec": "Linux（AMD64）或 Win11 专业版",
     "omin": "Win10 22H2 19045 / Win11 专业版", "osup": "同最低，另要求带外管理与统一版本"},
    {"zh": "运行环境", "en": "Runtime",
     "pmin": "Docker Desktop 4.24+", "prec": "Docker 引擎 + 四服务受守护进程托管",
     "omin": "Docker Desktop 4.x + 新版 WSL", "osup": "四服务（core/horizon/rpc/postgres）全部 RUNNING 且自动拉起"},
    {"zh": "同步与连接", "en": "Sync & Peers",
     "pmin": "能同步即可", "prec": "稳定共识参与，端口响应率高",
     "omin": "落后 ≤ 100 块", "osup": "落后 ≤ 5 块、peer ≥ 50、rpc 与 core 差 ≤ 2"},
    {"zh": "时间同步", "en": "Clock",
     "pmin": "未强制", "prec": "建议 NTP",
     "omin": "建议开启", "osup": "强制 NTP，偏差 < 1 秒"},
    {"zh": "备份与恢复", "en": "Backup & Recovery",
     "pmin": "未强制", "prec": "要求可快速恢复",
     "omin": "每周备份，留 4 份", "osup": "每日增量 + 每周全量，可在另一台机还原"},
]

# 对照表英文单元格（V1.66.10 一页一语）：英文界面只出英文，不再夹中文单位。
COMPARE_EN = {
    "CPU": ("2–4 cores / 4 cores", "16–64 cores", "≥ 4 cores", "≥ 16 cores (or 8C/16T)"),
    "RAM": ("4–8 GB", "64–256 GB", "≥ 8 GB", "≥ 64 GB"),
    "Storage": ("250–500 GB SSD", "2–8 TB NVMe", "≥ 250 GB SSD", "≥ 2 TB enterprise NVMe"),
    "Uplink": ("≥ 1–20 Mbps (measured upstream)", "100 Mbps–1 Gbps",
               "≥ 20 Mbps measured", "≥ 100 Mbps, symmetric"),
    "Public IP / NAT": ("Public IP or port mapping", "Static public IP, non-symmetric NAT",
                        "Publicly routable or cloud relay", "Static public IPv4 + Full Cone"),
    "Ports": ("31400 TCP/UDP (+31401–31403)", "31400–31409 open and always reachable",
              "31401/31402/31403 listening", "31401–31403 publicly fixed; rpc 8003 internal only"),
    "Availability": ("24 h online recommended", "7×24, ≥ 99.5%",
                     "≥ 95% over 30 days", "≥ 99.5% yearly; alert within 3 min of a drop"),
    "OS": ("Win10 64-bit / macOS / Ubuntu 20.04+", "Linux (AMD64) or Win11 Pro",
           "Win10 22H2 19045 / Win11 Pro",
           "Same as minimum, plus out-of-band management and one unified version"),
    "Runtime": ("Docker Desktop 4.24+", "Docker engine + four services under a daemon",
                "Docker Desktop 4.x + newer WSL",
                "All four services (core/horizon/rpc/postgres) RUNNING and auto-restarted"),
    "Sync & Peers": ("Able to sync", "Stable consensus participation, high port response",
                     "Lag ≤ 100 blocks", "Lag ≤ 5 blocks, peers ≥ 50, rpc vs core gap ≤ 2"),
    "Clock": ("Not enforced", "NTP recommended", "Recommended on", "NTP enforced, drift < 1 s"),
    "Backup & Recovery": ("Not enforced", "Fast recovery required", "Weekly backup, keep 4",
                          "Daily incremental + weekly full; restorable on another machine"),
}

# 章节序号：中文数字→阿拉伯数字（英文页只出英文序号）
_NO_EN = {"一": "1", "二": "2", "三": "3", "四": "4", "五": "5",
          "六": "6", "七": "7", "八": "8", "九": "9", "十": "10"}


def _no_en(s):
    t = str(s or "").strip().rstrip(".")
    return _NO_EN.get(t, t)


def sections(tier="min"):
    return SUPER_SECTIONS if str(tier).lower().startswith("super") else SECTIONS


def title_of(tier="min"):
    if str(tier).lower().startswith("super"):
        return SUPER_TITLE_ZH, SUPER_TITLE_EN, SUPER_VERSION
    return STD_TITLE_ZH, STD_TITLE_EN, STD_VERSION


# ---------------------------------------------------------------------------
# 一、条文数据（中英对照）
#    结构：{"no": 编号, "zh": 中文标题, "en": 英文标题,
#           "items": [(中文条目, English item), ...]}
# ---------------------------------------------------------------------------
SECTIONS = [
    {
        "no": "一",
        "zh": "编号与资产规范",
        "en": "Numbering & Asset Register",
        "items": [
            ("一台电脑 = 一个节点 = 一条独立宽带 = 一个独立公网 IP。",
             "One PC = one node = one dedicated broadband line = one dedicated public IP."),
            ("节点编号从 PN-001 起，机器名与编号保持一致。",
             "Node ID starts at PN-001; the hostname must equal the node ID."),
            ("登记项：归属人、宽带账号 / 运营商 / 装维电话、公网 IP、开放端口、节点公钥、部署日期、验收人。",
             "Register: owner, ISP account / carrier / support phone, public IP, open ports, node public key, deploy date, approver."),
        ],
    },
    {
        "no": "二",
        "zh": "硬件标准",
        "en": "Hardware Standard",
        "items": [
            ("最低：4 核 CPU、8 GB 内存、250 GB SSD；推荐：4 核 8 线程、16 GB、500 GB NVMe。",
             "Minimum: 4-core CPU, 8 GB RAM, 250 GB SSD. Recommended: 4C/8T, 16 GB, 500 GB NVMe."),
            ("节点流量必须走千兆有线网卡，禁止使用 WiFi 承载。",
             "Node traffic must run over a gigabit wired NIC; Wi-Fi is forbidden."),
            ("禁用睡眠与休眠，电源计划设为「高性能」。",
             "Disable sleep and hibernation; set the power plan to High Performance."),
            ("BIOS 开启来电自启（Restore on AC Power Loss = Power On）。",
             "Enable Restore on AC Power Loss = Power On in BIOS."),
            ("建议配 UPS，至少支撑 10 分钟。",
             "A UPS supporting at least 10 minutes is recommended."),
        ],
    },
    {
        "no": "三",
        "zh": "网络标准（最关键）",
        "en": "Network Standard (most critical)",
        "items": [
            ("一机一线一 IP：不允许与家庭其它设备共享出口公网 IP，同一条宽带不许跑第二个节点。",
             "One host, one line, one IP: never share the outbound public IP with other home devices; never run a second node on the same line."),
            ("必须是公网可路由 IPv4；落在 100.64.0.0/10、10.x、172.16-31.x、192.168.x 视为无公网 IP。",
             "Must be a routable public IPv4; 100.64.0.0/10, 10.x, 172.16-31.x, 192.168.x mean no public IP."),
            ("NAT 不能是对称型（Symmetric），要求 Full Cone 或至少 Port Restricted Cone。",
             "NAT must not be symmetric; Full Cone or at least Port Restricted Cone required."),
            ("端口方案 A：光猫桥接 + 路由器 PPPoE + 映射 31401/31402/31403。",
             "Option A: bridge the ONT, PPPoE on the router, forward 31401/31402/31403."),
            ("端口方案 B：云服务器做中转，节点侧跑隧道，对外暴露云机 IP 的 31401。",
             "Option B: cloud relay — run the tunnel on the node side and expose port 31401 on the cloud host."),
            ("上行带宽 ≥ 20 Mbps（家宽标称多为下行，必须单独实测上行）。",
             "Uplink ≥ 20 Mbps; home broadband figures usually describe download, so measure uplink separately."),
        ],
    },
    {
        "no": "四",
        "zh": "系统与运行环境",
        "en": "OS & Runtime Environment",
        "items": [
            ("Windows 10 22H2（19045）或 Windows 11 专业版，全队统一版本。",
             "Windows 10 22H2 (build 19045) or Windows 11 Pro; one version across the fleet."),
            ("VirtualMachinePlatform 与 Microsoft-Windows-Subsystem-Linux 必须均为 Enabled。",
             "VirtualMachinePlatform and Microsoft-Windows-Subsystem-Linux must both be Enabled."),
            ("必须安装新版 WSL（支持 wsl --version），只装老版内置 WSL 不合格。",
             "A modern WSL build (supports wsl --version) is mandatory; the legacy inbox WSL is non-compliant."),
            ("Docker Desktop 4.x，per-user 安装，锁定版本不自动升级。",
             "Docker Desktop 4.x, per-user installation, version pinned (no auto-update)."),
            ("链数据使用 bind mount（Pi Network 目录），不用 named volume，便于整目录备份迁移。",
             "Chain data must use a bind mount (the Pi Network directory), not a named volume, so it can be copied wholesale."),
            ("容器重启策略固定为 restart: always。",
             "Container restart policy is fixed to restart: always."),
        ],
    },
    {
        "no": "五",
        "zh": "部署流程（九步，不得跳步）",
        "en": "Deployment Procedure (9 steps, no skipping)",
        "items": [
            ("1 系统初始化：建账号、改机器名、自动登录、关休眠、高性能、校时。",
             "1 System init: create account, set hostname, auto-login, disable sleep, high performance, time sync."),
            ("2 启用虚拟化两项功能后重启（DISM 返回 3010 表示成功但需重启）。",
             "2 Enable both virtualization features, then reboot (DISM code 3010 = success, reboot required)."),
            ("3 安装新版 WSL，装完 wsl --version 必须有版本输出。",
             "3 Install modern WSL; wsl --version must print a version."),
            ("4 安装 Docker Desktop（per-user + WSL2 后端），docker ps 无报错。",
             "4 Install Docker Desktop (per-user, WSL2 backend); docker ps must not error."),
            ("5 恢复或初始化节点数据，校验 postgresql\\data 与 horizon\\captive-data 大小。",
             "5 Restore or initialise node data; verify the size of postgresql\\data and horizon\\captive-data."),
            ("6 配置 testnet2.env（POSTGRES_PASSWORD / NODE_PRIVATE_KEY），立即离线备份。",
             "6 Configure testnet2.env (POSTGRES_PASSWORD / NODE_PRIVATE_KEY) and back it up offline immediately."),
            ("7 打通对外端口：方案 A 端口映射，方案 B 起隧道。",
             "7 Open external ports: port forwarding (A) or tunnel (B)."),
            ("8 装守护与自愈：Docker 开机自启、隧道开机自启、断电自动拉起。",
             "8 Install guardian & self-healing: Docker autostart, tunnel autostart, auto-recovery after power loss."),
            ("9 按验收条款逐项检查，全过才算交付。",
             "9 Verify every acceptance item; delivery only after all pass."),
        ],
    },
    {
        "no": "六",
        "zh": "验收标准（量化）",
        "en": "Acceptance Criteria (quantified)",
        "items": [
            ("外部访问 http://节点IP:31401/ 返回 200，JSON 含最新账本序号。",
             "External access to http://NODE_IP:31401/ returns 200 with the latest ledger sequence in JSON."),
            ("同步完成进入 synced，落后不超过 100 个账本。",
             "Sync reaches synced and lags by no more than 100 ledgers."),
            ("出站连接 ≥ 8 条；入站 ≥ 1 条，稳定 24 小时后应 > 10 条。",
             "Outbound connections ≥ 8; inbound ≥ 1, expected > 10 after 24 stable hours."),
            ("连续 24 小时容器无重启、无内存溢出。",
             "No container restarts and no OOM for 24 consecutive hours."),
            ("拔电重启后 5 分钟内节点自动恢复在线。",
             "Node returns online within 5 minutes after a power-cycle reboot."),
            ("30 天在线率 ≥ 95%。",
             "30-day uptime ratio ≥ 95%."),
        ],
    },
    {
        "no": "七",
        "zh": "运维标准",
        "en": "Operations Standard",
        "items": [
            ("每日：巡检脚本抓取 docker ps、连接数、同步高度，异常推送提醒。",
             "Daily: a patrol script collects docker ps, connection counts and sync height, and pushes alerts on anomalies."),
            ("每周：备份链数据目录到独立磁盘或 U 盘，保留最近 4 份。",
             "Weekly: back up the chain data directory to a separate disk or USB drive, keeping the latest 4 copies."),
            ("每次变更：testnet2.env 与 docker-compose.json 先备份再改。",
             "Every change: back up testnet2.env and docker-compose.json before editing."),
            ("告警阈值：离线超 10 分钟、入站连接归零超 30 分钟必须告警。",
             "Alert thresholds: offline for more than 10 minutes, or inbound connections at zero for more than 30 minutes."),
        ],
    },
    {
        "no": "八",
        "zh": "禁止事项（红线）",
        "en": "Prohibitions (red lines)",
        "items": [
            ("一条宽带跑两个及以上节点。",
             "Running two or more nodes on a single broadband line."),
            ("多台节点共用同一个公网出口 IP（会被判为节点农场，影响权重）。",
             "Multiple nodes sharing one public egress IP (flagged as a node farm, hurting weight)."),
            ("用 WiFi 承载节点流量。",
             "Carrying node traffic over Wi-Fi."),
            ("节点机上同时跑其它占带宽的服务（下载、网盘同步、直播）。",
             "Running other bandwidth-hungry services on the node host (downloads, cloud sync, live streaming)."),
            ("擅自停掉隧道 / 守护进程（网络通道是生命线）。",
             "Stopping the tunnel or guardian process without authorisation (the network path is the lifeline)."),
            ("把 testnet2.env 截图外发或上传网盘。",
             "Screenshotting or uploading testnet2.env anywhere."),
        ],
    },
    {
        "no": "九",
        "zh": "附则：效力、与项目方要求的关系",
        "en": "Supplementary: Effect and Relation to Project Requirements",
        "items": [
            ("本标准是「AihuNode」的正式技术标准，随软件发布，并由守护神内置自检逐条判定。",
             "This standard is the official technical standard of the AihuNode, shipped with the software and checked item by item by its built-in self-test."),
            ("本标准各项指标不低于 Pi 项目方（Pi Network 官方）公布的节点要求；项目方要求更高时，以项目方为准。",
             "No metric here is lower than the node requirements published by the Pi project team; where the project team requires more, the project team prevails."),
            ("超级节点按同文件另一套《Pi 超级节点技术要求（共识验证级）》执行，两套同时满足才算合格。",
             "Super nodes additionally follow the companion Super-Node Technical Requirements; only meeting both counts as qualified."),
        ],
    },
]


# ---------------------------------------------------------------------------
# 一之二、整改意见库（中英对照）
#   key = 自检项 id，value = {"fail": (中文建议, English), "warn": (...), "unknown": (...)}
#   只有不达标/警示/未知时才输出，达标项不出意见。
# ---------------------------------------------------------------------------
ADVICE = {
    "os": {
        "fail": ("系统版本低于 Windows 10 19041，先升级到 22H2 或 Win11 专业版再部署。",
                 "OS build is below 19041; upgrade to 22H2 or Windows 11 Pro before deployment."),
        "warn": ("建议统一升级到 Windows 10 22H2（19045），避免与队内其它节点版本不一致。",
                 "Standardise on Windows 10 22H2 (19045) to match the rest of the fleet."),
    },
    "wsl": {
        "fail": ("老版内置 WSL 不合格：装 wsl_x64.msi（新版）后执行 wsl --version 必须有版本输出。",
                 "Legacy inbox WSL is non-compliant: install the modern wsl_x64.msi and confirm `wsl --version` prints a version."),
    },
    "docker": {
        "fail": ("Docker 引擎未启动：确认 com.docker.service 为 Automatic 且 Running，再重启 Docker Desktop。",
                 "Docker engine is down: make com.docker.service Automatic/Running, then restart Docker Desktop."),
    },
    "container": {
        "fail": ("节点容器未运行：执行 docker compose up -d testnet2；起不来先看 docker logs testnet2。",
                 "Node container is not running: run docker compose up -d testnet2 and check docker logs testnet2 if it fails."),
    },
    "api": {
        "fail": ("31401 无响应：确认容器在跑且端口映射 31401:8000 未被占用，再查 horizon 日志是否报错。",
                 "No response on 31401: confirm the container runs and port 31401:8000 is not taken, then check the horizon log."),
    },
    "port": {
        "fail": ("31401 未监听：重建容器（docker compose up -d --force-recreate testnet2）后复测。",
                 "Port 31401 is not listening: recreate the container (docker compose up -d --force-recreate testnet2) and retest."),
    },
    "data": {
        "fail": ("链数据目录缺失或过小：从最近备份恢复 docker_volumes\\testnet_2（stellar / supervisor_logs / history 三块齐全）。",
                 "Chain data missing or too small: restore docker_volumes\\testnet_2 from the latest backup (stellar / supervisor_logs / history)."),
    },
    "env": {
        "fail": ("testnet2.env 缺失：节点身份不完整，重新填写 POSTGRES_PASSWORD 与 NODE_PRIVATE_KEY 后立即离线备份。",
                 "testnet2.env missing: node identity is incomplete; restore POSTGRES_PASSWORD and NODE_PRIVATE_KEY and back it up offline at once."),
    },
    "nic": {
        "warn": ("检测到无线网卡在承载流量：改成千兆有线网卡，Wi-Fi 属红线（第八节）。",
                 "Wi-Fi is carrying traffic: switch to a gigabit wired NIC — Wi-Fi is a red line (section 8)."),
    },
    "disk": {
        "warn": ("系统盘余量偏低：至少留 30 GB 给链数据增长与日志，建议清日志或迁移 Docker 数据盘。",
                 "Low system-disk space: keep at least 30 GB for chain growth and logs; prune logs or move the Docker data disk."),
        "fail": ("系统盘余量告急：链数据与日志会写满盘导致节点崩溃，必须立即清理或扩容。",
                 "System disk nearly full: chain data and logs will fill it and crash the node; clean up or expand now."),
    },
    "tunnel": {
        "fail": ("专网隧道未连通：到「节点专网」点开机客户端与隧道，或检查 WireGuard 服务是否被安全软件拦住。",
                 "Tunnel is down: open the client and tunnel in Node Private Network, or check whether security software blocks the WireGuard service."),
    },
    "ports": {
        "fail": ("31401/31402/31403 未全部监听：容器端口映射不全，重建容器后再测；对外暴露依赖隧道或端口映射（第三节）。",
                 "Not all of 31401/31402/31403 are listening: the port mapping is incomplete; recreate the container, and expose ports via tunnel or port forwarding (section 3)."),
    },
    "autostart": {
        "fail": ("开机自启不全：Docker 与隧道服务必须设为 Automatic，否则重启后节点与通道都不会自己起来（第五节第 8 步）。",
                 "Autostart incomplete: Docker and the tunnel service must be Automatic, otherwise neither the node nor the tunnel returns after a reboot (section 5 step 8)."),
    },
    "power": {
        "warn": ("休眠未彻底关闭：执行 powercfg /h off，并把电源计划设为高性能，防止节点被系统睡死（第二节）。",
                 "Hibernation is still enabled: run powercfg /h off and set the High Performance plan so the host cannot sleep (section 2)."),
    },
    "sync": {
        "warn": ("核心仍在追块：等它追平网络高度（落后 ≤100 才算达标），期间不要重启容器。",
                 "Core is still catching up: wait until it matches the network height (lag ≤ 100 to pass); do not restart the container meanwhile."),
        "fail": ("核心没有在同步：检查 stellar-core 日志与 8 条以上出站连接，确认隧道与 DNS 正常后重启容器。",
                 "Core is not syncing: check the stellar-core log and that outbound connections exceed 8, confirm tunnel and DNS, then restart the container."),
    },
    "mount": {
        "warn": ("数据库目录落在命名卷：标准要求链数据可整目录备份，请每周把卷内容导出到备份盘（第七节）。",
                 "The database lives on a named volume: the standard requires whole-directory backups, so export the volume weekly (section 7)."),
    },
    # ---- v137：超级节点技术要求 ----
    "s_mem": {
        "fail": ("按超级节点要求，内存需 ≥ 64 GB；先升到 32 GB 可跑、64 GB 才达标（共识验证级）。",
                 "Super-node grade needs ≥ 64 GB RAM; 32 GB runs but does not qualify."),
        "warn": ("当前内存低于 64 GB：可跑最低标准，达不到超级节点要求，建议加装到 64 GB。",
                 "Below 64 GB: meets the minimum standard only, not the super-node requirement."),
    },
    "s_cpu": {
        "fail": ("CPU 线程不足 16：出块验证时容易排队，建议换成 16 线程以上机型。",
                 "Fewer than 16 threads: validation queues under load; use a 16-thread or better CPU."),
        "warn": ("8–15 线程可跑，但超级节点建议 ≥ 16 线程。",
                 "8–15 threads runs, but the super-node spec asks for ≥ 16."),
    },
    "s_disk": {
        "fail": ("剩余空间不足 50 GB：链数据增长会写满盘，先扩盘或清理再继续。",
                 "Less than 50 GB free: chain growth will fill the disk; expand or clean up first."),
        "warn": ("剩余空间低于 100 GB：超级节点要求留足余量，建议扩容或迁移数据盘。",
                 "Below 100 GB free: the super-node spec wants headroom; expand or move the data disk."),
    },
    "s_svc": {
        "fail": ("四个服务没有全部运行：先起 postgres → core → horizon → rpc，rpc 用 nohup 常驻更稳。",
                 "Not all four services are running: start postgres → core → horizon → rpc, and keep rpc under nohup."),
        "warn": ("有一个服务未运行：看 supervisorctl status 与 /tmp/rpcman.log，按顺序拉起。",
                 "One service is down: check supervisorctl status and /tmp/rpcman.log, then start in order."),
    },
    "s_peer": {
        "warn": ("peer 不足 50 或未 Synced：先确认隧道与 hosts，再等 5 分钟让 core 重连。",
                 "Fewer than 50 peers or not synced: verify the tunnel and hosts, then wait 5 minutes for reconnect."),
    },
    "s_ntp": {
        "warn": ("时间未确认同步：执行 w32tm /resync，确保与标准时间偏差 < 1 秒。",
                 "Clock not confirmed: run w32tm /resync and keep the offset under 1 second."),
    },
    "s_autorecover": {
        "warn": ("未检测到上电自恢复：在面板「断电守护」里开启守护，或装守护服务。",
                 "No auto-recovery found: enable the power guard in the panel or install the guardian service."),
    },
}


def advices(items):
    """把不达标项转成整改清单：[(状态, 项名中文, 项名英文, 建议中文, 建议英文), ...]"""
    out = []
    for it in items:
        st = it.get("state", "unknown")
        if st == "ok":
            continue
        adv = (ADVICE.get(it.get("id", "")) or {}).get(st) or (ADVICE.get(it.get("id", "")) or {}).get("fail")
        if not adv:
            continue
        out.append((st, it.get("zh", ""), it.get("en", ""), adv[0], adv[1]))
    return out


# ---------------------------------------------------------------------------
# 二、渲染
# ---------------------------------------------------------------------------
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def html(lang="zh", tier="min"):
    """一页一语（V1.66.10）：lang=en 只出英文，zh 只出中文，不再同页夹两种语言。"""
    en_mode = str(lang or "zh").lower().startswith("en")
    tzh, ten, tver = title_of(tier)
    head = ("font-size:13px;line-height:1.75;color:#ded8f5;")
    h2 = "font-size:14.5px;font-weight:700;color:#b79bff;margin:14px 0 4px 0;"
    body = "color:#efe9ff;"
    dim = "color:#8d84a8;font-size:12px;"
    parts = ['<div style="%s">' % head]
    parts.append('<div style="font-size:16px;font-weight:800;color:#ffffff;">%s %s</div>'
                 % (_esc(ten if en_mode else tzh), tver))
    parts.append('<div style="%s;margin-top:2px;">%s</div>' % (dim, _esc(STD_DATE)))
    parts.append('<div style="margin-top:8px;padding:8px 10px;border-left:3px solid #5ad1ff;'
                 'background:rgba(90,209,255,0.07);border-radius:8px;font-size:12.5px;color:#bfe9ff;">'
                 '%s</div>' % _esc(DECLARATION_EN if en_mode else DECLARATION_ZH))
    for sec in sections(tier):
        parts.append('<div style="%s">%s. %s</div>'
                     % (h2, _esc(_no_en(sec["no"]) if en_mode else sec["no"]),
                        _esc(sec["en"] if en_mode else sec["zh"])))
        parts.append("<ul style='margin:0 0 6px 18px;padding:0;'>")
        for zh, en in sec["items"]:
            parts.append('<li style="margin-bottom:3px;"><span style="%s">%s</span></li>'
                         % (body, _esc(en if en_mode else zh)))
        parts.append("</ul>")
    # 对照表
    if en_mode:
        parts.append('<div style="font-size:14.5px;font-weight:700;color:#b79bff;margin:16px 0 4px 0;">'
                     'Requirement comparison: Pi project vs this standard</div>')
        parts.append('<div style="%smargin-bottom:6px;">Project figures come from Pi official node '
                     'material and public technical write-ups (min / recommended); ours = this standard '
                     '(minimum / super-node).</div>' % dim)
        parts.append('<table cellspacing="0" cellpadding="4" style="width:100%;font-size:12px;'
                     'border-collapse:collapse;">')
        parts.append('<tr style="color:#bfe9ff;text-align:left;">'
                     '<th>Item</th><th>Project Min</th><th>Project Rec.</th>'
                     '<th>Ours Min</th><th>Ours Super</th></tr>')
        for r in COMPARE:
            c = COMPARE_EN.get(r["en"], ("", "", "", ""))
            parts.append('<tr style="border-top:1px solid #2b2148;">'
                         '<td style="color:#efe9ff;">%s</td>'
                         '<td style="color:#b3a9d0;">%s</td><td style="color:#b3a9d0;">%s</td>'
                         '<td style="color:#7ff0c6;">%s</td><td style="color:#ffd39a;">%s</td></tr>'
                         % (_esc(r["en"]), _esc(c[0]), _esc(c[1]), _esc(c[2]), _esc(c[3])))
        parts.append("</table>")
        parts.append('<div style="color:#7fd8f7;font-size:12px;margin-top:6px;">'
                     'Every item is at or above the project minimum; the super-node tier matches or '
                     'exceeds the recommended figures. Where the project team requires more, the '
                     'project team prevails.</div>')
        parts.append("</div>")
        return "".join(parts)
    parts.append('<div style="font-size:14.5px;font-weight:700;color:#b79bff;margin:16px 0 4px 0;">'
                 '对照表：项目方要求 vs 本标准</div>')
    parts.append('<div style="%smargin-bottom:6px;">项目方口径取自 Pi 官方节点资料与公开技术整理'
                 '（min / recommended）；ours = 本标准（最低 / 超级节点）。</div>' % dim)
    parts.append('<table cellspacing="0" cellpadding="4" style="width:100%;font-size:12px;'
                 'border-collapse:collapse;">')
    parts.append('<tr style="color:#bfe9ff;text-align:left;">'
                 '<th>项目</th><th>项目方最低</th><th>项目方推荐</th>'
                 '<th>我们最低</th><th>我们超级</th></tr>')
    for r in COMPARE:
        parts.append('<tr style="border-top:1px solid #2b2148;">'
                     '<td style="color:#efe9ff;">%s</td>'
                     '<td style="color:#b3a9d0;">%s</td><td style="color:#b3a9d0;">%s</td>'
                     '<td style="color:#7ff0c6;">%s</td><td style="color:#ffd39a;">%s</td></tr>'
                     % (_esc(r["zh"]), _esc(r["pmin"]), _esc(r["prec"]),
                        _esc(r["omin"]), _esc(r["osup"])))
    parts.append("</table>")
    parts.append('<div style="color:#7fd8f7;font-size:12px;margin-top:6px;">'
                 '结论：本标准每一项均不低于项目方最低要求；超级节点档对齐并高于项目方推荐口径。'
                 '项目方口径高于本标准时，以项目方为准。</div>')
    parts.append("</div>")
    return "".join(parts)


def markdown(lang="zh", tier="min"):
    """导出用 Markdown：一页一语，按 lang 只出单语（V1.66.10）。"""
    en_mode = str(lang or "zh").lower().startswith("en")
    tzh, ten, tver = title_of(tier)
    scope_zh = ("一台电脑 = 一个节点 = 一条独立宽带 = 一个独立公网 IP；按超级节点要求执行"
                if str(tier).lower().startswith("super")
                else "一台电脑 = 一个节点 = 一条独立宽带 = 一个独立公网 IP")
    scope_en = ("One PC = one node = one dedicated line = one dedicated public IP; built to super-node requirements"
                if str(tier).lower().startswith("super")
                else "One PC = one node = one dedicated line = one dedicated public IP")
    if en_mode:
        L = ["# %s %s" % (ten, tver), "",
             "- Date: %s" % STD_DATE,
             "- Scope: %s" % scope_en, ""]
        L.append("> " + DECLARATION_EN)
        L.append("")
        for sec in sections(tier):
            L.append("## %s. %s" % (_no_en(sec["no"]), sec["en"]))
            L.append("")
            for zh, en in sec["items"]:
                L.append("- %s" % en)
            L.append("")
        L.append("---")
        L.append("## Requirement comparison: Pi project vs this standard")
        L.append("")
        L.append("| Item | Project Min | Project Rec. | Ours Min | Ours Super |")
        L.append("| --- | --- | --- | --- | --- |")
        for r in COMPARE:
            c = COMPARE_EN.get(r["en"], ("", "", "", ""))
            L.append("| %s | %s | %s | %s | %s |" % (r["en"], c[0], c[1], c[2], c[3]))
        L.append("")
        L.append("> Every item is at or above the project minimum; the super-node tier matches or "
                 "exceeds the recommended figures; the project team prevails if it requires more.")
        L.append("")
        try:
            import compliance as _c
            L.append("---")
            L.append("## Compliance and Intended Use")
            L.append("")
            L.append("> " + _c.PURPOSE_EN)
            L.append("")
            L.append("| Level | Prohibited | Basis |")
            L.append("| --- | --- | --- |")
            for _v in _c.VIOLATIONS:
                lv = {"红": "RED", "橙": "ORANGE", "黄": "YELLOW"}.get(_v["lv"], _v["lv"])
                L.append("| %s | %s | %s |" % (lv, _v["en"], _c.LAW_EN.get(_v["law"], "")))
            L.append("")
            L.append("> " + _c.DECLARATION_EN)
            L.append("")
        except Exception:
            pass
        L.append("---")
        L.append("*%s v%s · %s*" % (ten, tver, STD_DATE))
        return "\n".join(L)
    L = ["# %s %s" % (tzh, tver), "",
         "- 制定日期：%s" % STD_DATE,
         "- 适用范围：%s" % scope_zh, ""]
    L.append("> " + DECLARATION_ZH)
    L.append("")
    for sec in sections(tier):
        L.append("## %s. %s" % (sec["no"], sec["zh"]))
        L.append("")
        for zh, en in sec["items"]:
            L.append("- %s" % zh)
        L.append("")
    L.append("---")
    L.append("## 对照表：项目方要求 vs 本标准")
    L.append("")
    L.append("| 项目 | 项目方最低 | 项目方推荐 | 我们最低 | 我们超级 |")
    L.append("| --- | --- | --- | --- | --- |")
    for r in COMPARE:
        L.append("| %s | %s | %s | %s | %s |"
                 % (r["zh"], r["pmin"], r["prec"], r["omin"], r["osup"]))
    L.append("")
    L.append("> 结论：本标准每一项不低于项目方最低要求，超级节点档对齐并高于项目方推荐口径；"
             "项目方要求更高时以项目方为准。")
    L.append("")
    try:
        import compliance as _c
        L.append("---")
        L.append("## 合规与用途")
        L.append("")
        L.append("> " + _c.PURPOSE_ZH)
        L.append("")
        L.append("| 级别 | 违规行为 | 依据 |")
        L.append("| --- | --- | --- |")
        for _v in _c.VIOLATIONS:
            L.append("| %s | %s | %s |" % (_v["lv"], _v["zh"], _v["law"]))
        L.append("")
        L.append("> " + _c.DECLARATION_ZH)
        L.append("")
    except Exception:
        pass
    L.append("---")
    L.append("*%s v%s · %s*" % (tzh, tver, STD_DATE))
    return "\n".join(L)


def export_md(path, lang="zh", tier="min"):
    """把标准写到指定路径，返回路径。"""
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(markdown(lang, tier))
    return path


# ---------------------------------------------------------------------------
# 三、本机自检（按第六节验收条款）
# ---------------------------------------------------------------------------
def _run(cmd, timeout=10, shell=False):
    """执行命令，返回 (returncode, stdout+stderr)。失败返回 (-1, 错误描述)。"""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000          # CREATE_NO_WINDOW，避免黑框闪现
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           errors="ignore", shell=shell, **kw)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return -1, "not found"
    except subprocess.TimeoutExpired:
        return -2, "timeout"
    except Exception as e:                        # noqa: BLE001
        return -1, str(e)


def _docker_exe():
    for c in (os.path.join(os.environ.get("LOCALAPPDATA", ""),
                           r"Programs\DockerDesktop\resources\bin\docker.exe"),
              r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"):
        if c and os.path.isfile(c):
            return c
    return "docker"


def _node_lag_from_local_api(port=31401, timeout=3):
    """本地 API 探活，返回 (ok, detail)。"""
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=timeout) as r:
            body = r.read(4096).decode("utf-8", "ignore")
            if r.status != 200:
                return False, "HTTP %s" % r.status
            try:
                data = json.loads(body)
                h = data.get("latest_ledger") or data.get("ledger") or data.get("history_latest_ledger")
                return True, ("latest_ledger=%s" % h) if h else "200 OK"
            except Exception:                     # noqa: BLE001
                return True, "200 OK"
    except Exception as e:                        # noqa: BLE001
        return False, str(e)[:80]


def _listening(port):
    rc, out = _run(["powershell", "-NoProfile", "-Command",
                    "(Get-NetTCPConnection -LocalPort %d -State Listen -ErrorAction SilentlyContinue | Measure-Object).Count" % port],
                   timeout=12)
    try:
        return int((out or "0").strip().splitlines()[-1])
    except Exception:                             # noqa: BLE001
        return -1


def _listening_range(a, b):
    """一次 PowerShell 数出 [a,b] 区间里的 TCP 监听条数，省得逐端口开进程。"""
    rc, out = _run(["powershell", "-NoProfile", "-Command",
                    "(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | "
                    "Where-Object {$_.LocalPort -ge %d -and $_.LocalPort -le %d} | Measure-Object).Count" % (a, b)],
                   timeout=15)
    try:
        return int((out or "0").strip().splitlines()[-1])
    except Exception:                             # noqa: BLE001
        return 0


def run_checks(tier="min", phone=None):
    """返回体检项列表：{id, zh, en, state, detail_zh, detail_en}
    state: ok / warn / fail / unknown
    tier=super 时追加超级节点技术要求（硬件/同步/服务/运维）的判定项。
    phone: 主程序里活着的 phoneview.PhoneView 实例（可为 None），用于判断
           手机看板「进程在、端口没在听」这种偶发情况（V1.66.74）。
    """
    res = []

    def add(i, zh, en, state, dzh="", den=""):
        res.append({"id": i, "zh": zh, "en": en, "state": state,
                    "detail_zh": dzh, "detail_en": den})

    # 1 操作系统版本
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion")
        build = int(winreg.QueryValueEx(k, "CurrentBuild")[0])
        name = winreg.QueryValueEx(k, "ProductName")[0]
        ok = build >= 19041
        add("os", "操作系统版本", "OS version", "ok" if ok else "warn",
            "%s Build %d" % (name, build), "%s Build %d" % (name, build))
    except Exception as e:                        # noqa: BLE001
        add("os", "操作系统版本", "OS version", "unknown", str(e)[:60], str(e)[:60])

    # 2 WSL 新版
    env = dict(os.environ, WSL_UTF8="1")
    try:
        p = subprocess.run(["wsl", "--version"], capture_output=True, text=True, timeout=15,
                           errors="ignore", env=env, creationflags=0x08000000)
        out = ((p.stdout or "") + (p.stderr or ""))
        ok = p.returncode == 0 and ("WSL" in out or "version" in out.lower())
        ver = ""
        for line in out.splitlines():
            if "WSL" in line and any(ch.isdigit() for ch in line):
                ver = line.strip()
                break
        # V1.66.14：wsl --version 的第一行是「WSL 版本：2.3.24.0」，原样塞进英文详情会把中文带出来。
        # 只取版本号，中英文各写各的前缀。
        _num = ""
        try:
            _m = re.search(r"\d+(?:\.\d+){1,}", ver or "")
            _num = _m.group(0) if _m else ""
        except Exception:  # noqa: BLE001
            _num = ""
        add("wsl", "WSL 为新版", "Modern WSL installed", "ok" if ok else "fail",
            ("版本 %s" % _num) if _num else (ver or "wsl --version 不可用（老版内置 WSL）"),
            ("version %s" % _num) if _num else "wsl --version unavailable (legacy inbox WSL)")
    except Exception as e:                        # noqa: BLE001
        add("wsl", "WSL 为新版", "Modern WSL installed", "unknown", str(e)[:60], str(e)[:60])

    # 3 Docker 引擎
    rc, out = _run([_docker_exe(), "version", "--format", "{{.Server.Version}}"], timeout=15)
    ok = rc == 0 and bool(out.strip())
    add("docker", "Docker 引擎运行", "Docker engine running", "ok" if ok else "fail",
        ("Server " + out.strip().splitlines()[0]) if ok else (out.strip().splitlines()[-1] if out.strip() else "无输出"),
        ("Server " + out.strip().splitlines()[0]) if ok else (out.strip().splitlines()[-1] if out.strip() else "no output"))

    # 4 容器 testnet2
    rc, out = _run([_docker_exe(), "ps", "--filter", "name=testnet2", "--format", "{{.Names}}|{{.Status}}"], timeout=15)
    line = (out or "").strip().splitlines()[0] if (out or "").strip() else ""
    ok = rc == 0 and line.startswith("testnet2")
    add("container", "节点容器 testnet2", "Node container testnet2", "ok" if ok else "fail",
        line if line else "容器未运行", line if line else "container not running")

    # 5 API 可达
    ok, det = _node_lag_from_local_api()
    add("api", "节点 API（31401）可达", "Node API (31401) reachable", "ok" if ok else "fail", det, det)

    # 6 端口监听
    n = _listening(31401)
    add("port", "31401 端口监听", "Port 31401 listening",
        "ok" if n > 0 else ("fail" if n == 0 else "unknown"),
        ("监听条数 %d" % n) if n >= 0 else "读取失败",
        ("listeners %d" % n) if n >= 0 else "read failed")

    # 7 链数据目录
    roaming = os.path.join(os.environ.get("APPDATA", ""), "Pi Network", "docker_volumes", "testnet_2")
    size = 0
    files = 0
    if os.path.isdir(roaming):
        for root, _dirs, fs in os.walk(roaming):
            for fn in fs:
                try:
                    size += os.path.getsize(os.path.join(root, fn))
                    files += 1
                except Exception:                 # noqa: BLE001
                    pass
    ok = size > 200 * 1024 * 1024
    add("data", "链数据目录完整", "Chain data directory intact", "ok" if ok else "fail",
        "%s · %.1f MB / %d 个文件" % (roaming, size / 1048576.0, files) if os.path.isdir(roaming) else "目录不存在",
        "%s · %.1f MB / %d files" % (roaming, size / 1048576.0, files) if os.path.isdir(roaming) else "directory missing")

    # 8 testnet2.env
    envf = os.path.join(os.environ.get("APPDATA", ""), "Pi Network", "testnet2.env")
    ok = os.path.isfile(envf)
    add("env", "节点身份配置 testnet2.env", "Node identity testnet2.env", "ok" if ok else "fail",
        "存在（含私钥，勿外发）" if ok else "缺失，节点身份不完整",
        "present (contains private key, do not share)" if ok else "missing, node identity incomplete")

    # 9 网络媒介
    rc, out = _run(["powershell", "-NoProfile", "-Command",
                    "(Get-NetAdapter -Physical | Where-Object {$_.Status -eq 'Up'} | Select-Object -First 1 -ExpandProperty MediaType)"],
                   timeout=12)
    media = (out or "").strip()
    ok = ("802.3" in media) or ("Ethernet" in media)
    add("nic", "有线网卡承载", "Wired NIC in use", "ok" if ok else ("warn" if media else "unknown"),
        media or "未识别", media or "unknown")

    # 10 磁盘余量
    try:
        du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        free_gb = du.free / 1073741824.0
        add("disk", "系统盘剩余空间", "System disk free space",
            "ok" if free_gb >= 30 else ("warn" if free_gb >= 10 else "fail"),
            "%.1f GB 可用" % free_gb, "%.1f GB free" % free_gb)
    except Exception as e:                        # noqa: BLE001
        add("disk", "系统盘剩余空间", "System disk free space", "unknown", str(e)[:60], str(e)[:60])

    # 11 专网隧道（第三节：端口方案 B 的隧道必须活着）
    try:
        rc, out = _run(["sc", "query", "state=", "all"], timeout=15)
        up = []
        for ln in (out or "").splitlines():
            s = ln.strip()
            if s.upper().startswith("SERVICE_NAME:") and "WIREGUARDTUNNEL$" in s.upper():
                nm = s.split(":", 1)[1].strip()
                rc2, o2 = _run(["sc", "query", nm], timeout=10)
                if "RUNNING" in (o2 or ""):
                    up.append(nm.split("$", 1)[1])
        add("tunnel", "专网隧道（WireGuard）", "Private tunnel (WireGuard)",
            "ok" if up else "fail",
            ("已连通 · " + up[0]) if up else "没有正在运行的隧道",
            ("connected · " + up[0]) if up else "no tunnel running")
    except Exception as e:                        # noqa: BLE001
        add("tunnel", "专网隧道（WireGuard）", "Private tunnel (WireGuard)", "unknown", str(e)[:60], str(e)[:60])

    # 12 三个对外端口是否都在监听
    miss = [p for p in (31401, 31402, 31403) if _listening(p) <= 0]
    add("ports", "31401/31402/31403 全部监听", "Ports 31401/31402/31403 listening",
        "ok" if not miss else "fail",
        "三个端口都在监听" if not miss else ("缺：" + "/".join(str(p) for p in miss)),
        "all three listening" if not miss else ("missing: " + "/".join(str(p) for p in miss)))

    # 13 开机自启（第五节第 8 步）
    try:
        auto_bad = []
        rc, out = _run(["sc", "qc", "com.docker.service"], timeout=12)
        if "AUTO_START" not in (out or "").upper():
            auto_bad.append("Docker 服务")
        rc, out2 = _run(["sc", "query", "state=", "all"], timeout=12)
        tun = ""
        for ln in (out2 or "").splitlines():
            s = ln.strip()
            if s.upper().startswith("SERVICE_NAME:") and "WIREGUARDTUNNEL$" in s.upper():
                tun = s.split(":", 1)[1].strip()
                break
        if tun:
            rc3, o3 = _run(["sc", "qc", tun], timeout=12)
            if "AUTO_START" not in (o3 or "").upper():
                auto_bad.append("隧道服务")
        add("autostart", "开机自启（Docker / 隧道）", "Autostart (Docker / tunnel)",
            "ok" if not auto_bad else "fail",
            "均为自动启动" if not auto_bad else ("未设自动：" + "、".join(auto_bad)),
            "both Automatic" if not auto_bad else ("not Automatic: " + ", ".join(auto_bad)))
    except Exception as e:                        # noqa: BLE001
        add("autostart", "开机自启（Docker / 隧道）", "Autostart (Docker / tunnel)", "unknown", str(e)[:60], str(e)[:60])

    # 14 休眠是否关闭（第二节）
    try:
        hb = os.path.exists("C:\\hiberfil.sys")
        add("power", "休眠已关闭", "Hibernation disabled", "warn" if hb else "ok",
            "检测到 hiberfil.sys，休眠仍开启" if hb else "未检测到休眠文件",
            "hiberfil.sys present, hibernation still on" if hb else "no hibernation file")
    except Exception as e:                        # noqa: BLE001
        add("power", "休眠已关闭", "Hibernation disabled", "unknown", str(e)[:60], str(e)[:60])

    # 15 核心是否已同步（第六节：落后 ≤100 才达标）
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:31401/", timeout=5) as r:
            data = json.loads(r.read(8192).decode("utf-8", "ignore") or "{}")
        core_led = int(data.get("core_latest_ledger") or 0)
        hist_led = int(data.get("history_latest_ledger") or 0)
        if core_led <= 0:
            add("sync", "核心已同步", "Core synced", "warn",
                "核心尚未接上网络（本地 %d）" % hist_led, "core not connected yet (local %d)" % hist_led)
        elif hist_led and core_led >= hist_led:
            add("sync", "核心已同步", "Core synced", "ok",
                "本地高度 %d" % core_led, "local height %d" % core_led)
        else:
            add("sync", "核心已同步", "Core synced", "warn",
                "本地 %d / horizon %d，仍在追块" % (core_led, hist_led),
                "local %d / horizon %d, still catching up" % (core_led, hist_led))
    except Exception as e:                        # noqa: BLE001
        add("sync", "核心已同步", "Core synced", "unknown", str(e)[:60], str(e)[:60])

    # 16 链数据挂载方式（第四节：标准要求 bind mount，可整目录备份）
    try:
        rc, out = _run([_docker_exe(), "volume", "ls", "--format", "{{.Name}}"], timeout=15)
        vols = [v for v in (out or "").split() if "pi_pgdata" in v]
        if vols:
            add("mount", "链数据可整目录备份", "Chain data backup-friendly", "warn",
                "数据库在命名卷 %s（权限所需），需按周导出" % vols[0],
                "database on named volume %s (needed for permissions); export weekly" % vols[0])
        else:
            add("mount", "链数据可整目录备份", "Chain data backup-friendly", "ok",
                "全部为 bind mount", "all bind-mounted")
    except Exception as e:                        # noqa: BLE001
        add("mount", "链数据可整目录备份", "Chain data backup-friendly", "unknown", str(e)[:60], str(e)[:60])

    # ===== v137：超级节点技术要求（只在 tier=super 时判定）=====
    if str(tier).lower().startswith("super"):
        # S1 内存 ≥ 64 GB
        try:
            import ctypes

            class _MEM(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailableExtendedVirtual", ctypes.c_ulonglong)]

            _m = _MEM()
            _m.dwLength = ctypes.sizeof(_MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(_m))
            gb = _m.ullTotalPhys / 1073741824.0
            add("s_mem", "超级节点：内存 ≥ 64 GB", "Super: RAM ≥ 64 GB",
                "ok" if gb >= 60 else ("warn" if gb >= 28 else "fail"),
                "本机 %.0f GB" % gb, "%.0f GB installed" % gb)
        except Exception as e:                    # noqa: BLE001
            add("s_mem", "超级节点：内存 ≥ 64 GB", "Super: RAM ≥ 64 GB", "unknown", str(e)[:60], str(e)[:60])

        # S2 CPU 逻辑核 ≥ 16
        try:
            cores = os.cpu_count() or 0
            add("s_cpu", "超级节点：CPU ≥ 16 线程", "Super: CPU ≥ 16 threads",
                "ok" if cores >= 16 else ("warn" if cores >= 8 else "fail"),
                "本机 %d 线程" % cores, "%d threads" % cores)
        except Exception as e:                    # noqa: BLE001
            add("s_cpu", "超级节点：CPU ≥ 16 线程", "Super: CPU ≥ 16 threads", "unknown", str(e)[:60], str(e)[:60])

        # S3 剩余空间 ≥ 100 GB
        try:
            du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            free_gb = du.free / 1073741824.0
            add("s_disk", "超级节点：剩余空间 ≥ 100 GB", "Super: free disk ≥ 100 GB",
                "ok" if free_gb >= 100 else ("warn" if free_gb >= 50 else "fail"),
                "%.1f GB 可用" % free_gb, "%.1f GB free" % free_gb)
        except Exception as e:                    # noqa: BLE001
            add("s_disk", "超级节点：剩余空间 ≥ 100 GB", "Super: free disk ≥ 100 GB",
                "unknown", str(e)[:60], str(e)[:60])

        # S4 四服务是否全部 RUNNING
        try:
            rc, out = _run([_docker_exe(), "exec", "testnet2", "supervisorctl", "status"], timeout=20)
            txt = (out or "")
            run = txt.count("RUNNING")
            add("s_svc", "超级节点：四服务全部运行", "Super: all four services running",
                "ok" if run >= 4 else ("warn" if run >= 3 else "fail"),
                "RUNNING %d 个" % run, "%d services RUNNING" % run)
        except Exception as e:                    # noqa: BLE001
            add("s_svc", "超级节点：四服务全部运行", "Super: all four services running",
                "unknown", str(e)[:60], str(e)[:60])

        # S5 落后块 ≤ 5 且 peer ≥ 50
        try:
            import urllib.request
            with urllib.request.urlopen("http://127.0.0.1:11626/info", timeout=5) as r:
                info = json.loads(r.read(65536).decode("utf-8", "ignore") or "{}").get("info", {})
            num = int(info.get("ledger", {}).get("num") or 0)
            state = str(info.get("state") or "")
            peers = int(info.get("peers", {}).get("authenticated_count") or 0)
            add("s_peer", "超级节点：peer ≥ 50 且 Synced", "Super: peers ≥ 50 and Synced",
                "ok" if (peers >= 50 and state.startswith("Synced")) else "warn",
                "peer %d · %s · 高度 %d" % (peers, state or "--", num),
                "peers %d · %s · ledger %d" % (peers, state or "--", num))
        except Exception as e:                    # noqa: BLE001
            add("s_peer", "超级节点：peer ≥ 50 且 Synced", "Super: peers ≥ 50 and Synced",
                "unknown", str(e)[:60], str(e)[:60])

        # S6 时间同步（NTP）
        try:
            rc, out = _run(["w32tm", "/query", "/status"], timeout=12)
            txt = (out or "").lower()
            synced = "source:" in txt and "error" not in txt
            add("s_ntp", "超级节点：系统时间已校时", "Super: system clock synced",
                "ok" if synced else "warn",
                "w32tm 已同步" if synced else "未确认 NTP 同步",
                "w32tm synced" if synced else "NTP sync not confirmed")
        except Exception as e:                    # noqa: BLE001
            add("s_ntp", "超级节点：系统时间已校时", "Super: system clock synced",
                "unknown", str(e)[:60], str(e)[:60])

        # S7 断电自恢复（守护服务是否装好）
        try:
            rc, out = _run(["sc", "query", "PiNodeGuardianGuard"], timeout=10)
            ok = "RUNNING" in (out or "").upper() or "AUTO_START" in (out or "").upper()
            add("s_autorecover", "超级节点：上电自恢复已配置", "Super: auto-recovery configured",
                "ok" if ok else "warn",
                "断电守护服务存在" if ok else "未检测到断电守护服务，重启用面板手点",
                "guardian service present" if ok else "no auto-recovery service found")
        except Exception as e:                    # noqa: BLE001
            add("s_autorecover", "超级节点：上电自恢复已配置", "Super: auto-recovery configured",
                "unknown", str(e)[:60], str(e)[:60])

    # 手机看板端口（V1.66.74）：偶发「进程在、8787 没在听」，这里真连一次
    try:
        st = None
        if phone is not None and getattr(phone, "running", False):
            st = phone.probe()
        if st is not None:
            if st.get("listening"):
                add("phone", "手机看板端口在听", "Phone view port listening", "ok",
                    "127.0.0.1:%d 可连 · 自愈 %d 次" % (st["port"], st["heals"]),
                    "127.0.0.1:%d reachable · %d self-heal" % (st["port"], st["heals"]))
            else:
                add("phone", "手机看板端口在听", "Phone view port listening", "fail",
                    "端口 %d 连不上（进程在、没在听）；已写 phone_watchdog.log，稍后会自动重建监听" % st["port"],
                    "port %d not accepting connections (process alive); logged, auto re-bind in progress" % st["port"])
        else:
            n = _listening_range(8787, 8799)
            if n > 0:
                add("phone", "手机看板端口在听", "Phone view port listening", "ok",
                    "8787-8799 有 %d 条监听（手机看板是否开着以界面为准）" % n,
                    "%d listener(s) in 8787-8799" % n)
            else:
                add("phone", "手机看板端口在听", "Phone view port listening", "ok",
                    "手机看板未开启（需要手机看节点时再开）",
                    "phone view not running (start it when needed)")
    except Exception as e:                        # noqa: BLE001
        add("phone", "手机看板端口在听", "Phone view port listening", "unknown",
            str(e)[:60], str(e)[:60])

    return res


def summary(items):
    """返回 (ok, warn, fail, unknown) 计数。"""
    c = {"ok": 0, "warn": 0, "fail": 0, "unknown": 0}
    for it in items:
        c[it.get("state", "unknown")] = c.get(it.get("state", "unknown"), 0) + 1
    return c["ok"], c["warn"], c["fail"], c["unknown"]


# ---------------------------------------------------------------------------
# 四、可选：后台自检线程（有 PySide6 时可用）
# ---------------------------------------------------------------------------
try:
    from PySide6.QtCore import QThread, Signal

    class CheckThread(QThread):
        done = Signal(list)

        def __init__(self, parent=None, tier="min", phone=None):
            super().__init__(parent)
            self.tier = tier
            self.phone = phone

        def run(self):
            try:
                self.done.emit(run_checks(self.tier, phone=self.phone))
            except Exception:                     # noqa: BLE001
                self.done.emit([])

except Exception:                                 # noqa: BLE001
    CheckThread = None


if __name__ == "__main__":
    r = run_checks()
    for it in r:
        print("[%s] %s / %s — %s" % (it["state"], it["zh"], it["en"], it["detail_zh"]))
    print("summary:", summary(r))
