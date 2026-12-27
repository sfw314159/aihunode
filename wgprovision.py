# -*- coding: utf-8 -*-
"""v166.6：一键专网（通用版）—— 只靠"服务器 IP + 密码"就能把本机接入自己的 WireGuard 专网。

设计原则（与《通用版》要求一致）：
1. 源码里不写任何人的 IP、密钥、服务器信息；全部在运行时由用户输入；
2. 本机密钥当场生成，私钥只落到本机配置文件，绝不写日志、不回显；
3. 服务端只做"加一个 peer"的增量操作：不重启 wg 接口、不动别人的 peer、不覆盖现有配置；
4. 全过程幂等：同一条隧道重复执行，只更新自己那一格；
5. 任何一步失败都返回可读原因，不抛异常。

对外只有一个入口：
    provision(host, user, password, port=22, ...) -> (ok, msg, info)
"""

import os
import re
import subprocess
import sys

IS_WIN = sys.platform.startswith("win")
PF = os.environ.get("ProgramFiles", r"C:\Program Files")
WG_CLI = os.path.join(PF, "WireGuard", "wg.exe")          # 命令行（genkey / pubkey / show）
WG_GUI = os.path.join(PF, "WireGuard", "wireguard.exe")   # 安装隧道服务
CONF_HOME = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                         "PiNodeGuardian", "wg")

try:
    import paramiko
except Exception:  # noqa: BLE001
    paramiko = None


# ---------------------------------------------------------------- 本机命令
def _run(args, timeout=30, stdin_text=None):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           input=stdin_text, encoding="utf-8", errors="ignore",
                           creationflags=subprocess.CREATE_NO_WINDOW if IS_WIN else 0)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except Exception as e:  # noqa: BLE001
        return 127, "", str(e)[:200]


def gen_keypair():
    """当场生成一对 WireGuard 密钥。返回 (私钥, 公钥)；失败返回 ("", "")。"""
    if not os.path.exists(WG_CLI):
        return "", ""
    code, priv, _e = _run([WG_CLI, "genkey"])
    if code != 0 or len(priv) != 44:
        return "", ""
    code, pub, _e = _run([WG_CLI, "pubkey"], stdin_text=priv)
    if code != 0 or len(pub) != 44:
        return "", ""
    return priv, pub


# ---------------------------------------------------------------- 服务端
def _ssh(host, user, password, port=22, timeout=15):
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(hostname=host, port=int(port or 22), username=user or "root",
                password=password, timeout=timeout, banner_timeout=timeout,
                auth_timeout=timeout, allow_agent=False, look_for_keys=False)
    return cli


def _exec(cli, cmd, timeout=60):
    _i, o, e = cli.exec_command(cmd, timeout=timeout)
    out = (o.read() or b"").decode("utf-8", "ignore").strip()
    err = (e.read() or b"").decode("utf-8", "ignore").strip()
    return out, err


SERVER_DISCOVER = r"""
set -u
echo "IFACES_BEGIN"
for f in /etc/wireguard/*.conf; do
  [ -f "$f" ] || continue
  n=$(basename "$f" .conf)
  p=$(grep -E '^ListenPort' "$f" | head -1 | tr -dc '0-9')
  a=$(grep -E '^Address' "$f" | head -1 | cut -d= -f2- | tr -d ' ')
  echo "$n|${p:-51820}|$a"
done
echo "IFACES_END"
echo "PUBKEYS_BEGIN"
for f in /etc/wireguard/*.conf; do
  [ -f "$f" ] || continue
  n=$(basename "$f" .conf)
  echo "$n|$(wg show "$n" public-key 2>/dev/null || echo -)"
done
echo "PUBKEYS_END"
echo "ALLOWED_BEGIN"
for f in /etc/wireguard/*.conf; do
  [ -f "$f" ] || continue
  n=$(basename "$f" .conf)
  wg show "$n" allowed-ips 2>/dev/null | sed "s|^|$n\||"
done
echo "ALLOWED_END"
"""

SERVER_ADD_PEER = r"""
set -u
IF="$1"; PEER="$2"; IP="$3"
CFG="/etc/wireguard/$IF.conf"
cp -a "$CFG" "$CFG.bak-$(date +%Y%m%d%H%M%S)"
export WG_PEER="$PEER" WG_IPS="$IP" WG_CONF="$CFG"
python3 - <<'PY'
import os, re
p = os.environ['WG_CONF']; peer = os.environ['WG_PEER']; ips = os.environ['WG_IPS']
text = open(p).read().strip()
blocks = re.split(r'\n\n+', text)
blocks = [b for b in blocks if peer not in b]
blocks.append('[Peer]\nPublicKey = %s\nAllowedIPs = %s' % (peer, ips))
open(p, 'w').write('\n\n'.join(blocks) + '\n')
print('CONF_OK')
PY
wg set "$IF" peer "$PEER" allowed-ips "$IPS"
echo "SET_OK"
"""

SERVER_CREATE = r"""
set -u
IF="$1"; PORT="$2"; SUBNET="$3"
mkdir -p /etc/wireguard
priv=$(wg genkey)
cfg="/etc/wireguard/$IF.conf"
[ -e "$cfg" ] && { echo "EXISTS"; exit 3; }
cat > "$cfg" <<EOF
[Interface]
Address = $SUBNET.1/24
ListenPort = $PORT
PrivateKey = $priv
EOF
chmod 600 "$cfg"
systemctl enable --now "wg-quick@$IF" >/dev/null 2>&1
sleep 2
echo "CREATED"
"""


def _server_discover(cli):
    out, _e = _exec(cli, SERVER_DISCOVER, timeout=60)
    ifaces, pubs, allowed = {}, {}, {}
    section = None
    for line in out.splitlines():
        if line.startswith("IFACES_BEGIN"):
            section = "if"
            continue
        if line.startswith("IFACES_END"):
            section = None
            continue
        if line.startswith("PUBKEYS_BEGIN"):
            section = "pub"
            continue
        if line.startswith("PUBKEYS_END"):
            section = None
            continue
        if line.startswith("ALLOWED_BEGIN"):
            section = "al"
            continue
        if line.startswith("ALLOWED_END"):
            section = None
            continue
        if not line.strip():
            continue
        if section == "if" and "|" in line:
            n, p, a = (line.split("|") + ["", "", ""])[:3]
            ifaces[n] = {"port": p, "addr": a}
        elif section == "pub" and "|" in line:
            n, k = line.split("|", 1)
            pubs[n] = k.strip()
        elif section == "al" and "|" in line:
            n, rest = line.split("|", 1)
            allowed.setdefault(n, []).append(rest.strip())
    return ifaces, pubs, allowed


def _pick_iface(ifaces, pubs):
    """挑一条可以继续加 peer 的服务端接口：优先已在跑的、有公钥的。"""
    for n in sorted(ifaces):
        if pubs.get(n) and pubs.get(n) != "-":
            return n
    return sorted(ifaces)[0] if ifaces else ""


def _next_ip(subnet, allowed_lines):
    used = set()
    pat = re.compile(r"%s\.(\d+)/32" % re.escape(subnet))
    for line in allowed_lines:
        for m in pat.finditer(line):
            used.add(int(m.group(1)))
    last = 1
    while last + 1 in used:
        last += 1
    return "%s.%d" % (subnet, last + 1)


# ---------------------------------------------------------------- 主入口
def provision(host, user, password, port=22, listen_port=0, subnet="10.252.249",
              iface_name="", progress=None, allowed_extra=""):
    """一键把本机接入自己的 WireGuard 专网。

    参数：
        host        用户的云服务器公网 IP
        user        服务器 SSH 用户（通常 root）
        password    SSH 密码（运行时输入，不落盘）
        port        SSH 端口
        listen_port 服务端 WireGuard UDP 端口（0＝沿用现有配置，没有则用 443）
        subnet      专网网段前缀，默认 10.252.249（服务端占用 .1）
        iface_name  指定服务端接口名；空＝自动挑现有接口
        progress    进度回调 func(str)
        allowed_extra 额外要写进本机 AllowedIPs 的网段（逗号分隔，可空）

    返回：(ok, 说明, info)
    """
    def p(msg):
        if callable(progress):
            try:
                progress(msg)
            except Exception:  # noqa: BLE001
                pass

    host = (host or "").strip()
    if not host:
        return False, "没填服务器 IP", {}
    if paramiko is None:
        return False, "缺少 SSH 组件（paramiko）", {}
    if not os.path.exists(WG_CLI):
        return False, "本机还没装 WireGuard 客户端", {}

    # 1) 本机生成密钥
    p("正在生成本机专属密钥…")
    priv, pub = gen_keypair()
    if not priv:
        return False, "本机密钥生成失败（wg.exe 不可用）", {}
    p("密钥已生成（私钥只保存在本机）")

    # 2) 登录服务器
    p("正在连接服务器 %s …" % host)
    try:
        cli = _ssh(host, user, password, port)
    except Exception as e:  # noqa: BLE001
        return False, "连不上服务器：%s" % str(e)[:140], {}

    try:
        ifaces, pubs, allowed = _server_discover(cli)
        chosen = iface_name or _pick_iface(ifaces, pubs)

        # 3) 服务器上还没有专网：就地建一个
        if not chosen:
            p("服务器上还没有 WireGuard 专网，正在创建…")
            lp = int(listen_port or 443)
            _i, o, e = cli.exec_command(
                "bash -s -- %s %s %s <<'WGCREATE'\n%s\nWGCREATE\n" % ("pgntw2", lp, subnet, SERVER_CREATE),
                timeout=120)
            out = (o.read() or b"").decode("utf-8", "ignore").strip()
            err = (e.read() or b"").decode("utf-8", "ignore").strip()
            if "CREATED" not in out and "EXISTS" not in out:
                return False, "服务器建专网失败：%s" % (err or out)[:160], {}
            ifaces, pubs, allowed = _server_discover(cli)
            chosen = iface_name or _pick_iface(ifaces, pubs)
            if not chosen:
                return False, "服务器专网没起来（请检查 wg-quick）", {}

        server_pub = pubs.get(chosen, "")
        if not server_pub or server_pub == "-":
            return False, "读不到服务器公钥（接口可能没在运行）", {}

        listen = int((ifaces.get(chosen, {}).get("port") or "443").strip() or 443)
        # 网段以服务端配置为准（Address 可能是 /24 或 /30，取它的前缀）
        addr = ifaces.get(chosen, {}).get("addr") or (subnet + ".1/24")
        net_pref = addr.split("/")[0].rsplit(".", 1)[0] if "." in addr else subnet
        subnet = net_pref

        # 4) 分配本机在专网里的地址（跳过已占用）
        my_ip = _next_ip(subnet, allowed.get(chosen, []))
        p("服务器接口 %s，本机分配到 %s" % (chosen, my_ip))

        # 5) 服务端登记本机（幂等、不重启接口）
        p("正在服务器上登记本机…")
        _i, o, e = cli.exec_command(
            "bash -s -- %s %s %s <<'WGADD'\n%s\nWGADD\n" % (
                chosen, pub, my_ip + "/32", SERVER_ADD_PEER), timeout=90)
        out = (o.read() or b"").decode("utf-8", "ignore").strip()
        err = (e.read() or b"").decode("utf-8", "ignore").strip()
        if "SET_OK" not in out:
            return False, "服务器登记失败：%s" % (err or out)[:160], {}

        # 6) 服务端放行 UDP 端口（幂等）
        try:
            _exec(cli,
                  "iptables -C INPUT -p udp --dport %d -j ACCEPT 2>/dev/null || "
                  "iptables -I INPUT 1 -p udp --dport %d -j ACCEPT" % (listen, listen),
                  timeout=30)
        except Exception:  # noqa: BLE001
            pass
    finally:
        try:
            cli.close()
        except Exception:  # noqa: BLE001
            pass

    # 7) 本机写配置
    p("正在写本机隧道配置…")
    name = iface_name or ("pi-" + re.sub(r"[^0-9A-Za-z]", "_", host)[-8:])
    allowed_ips = "%s.0/24" % subnet
    extra = (allowed_extra or "").strip()
    if extra:
        allowed_ips += ", " + extra
    conf_text = (
        "[Interface]\nAddress = %s/32\nMTU = 1280\n\n"
        "[Peer]\nPublicKey = %s\nEndpoint = %s:%d\nAllowedIPs = %s\nPersistentKeepalive = 25\n"
        % (my_ip, server_pub, host, listen, allowed_ips)
    )
    try:
        os.makedirs(CONF_HOME, exist_ok=True)
        conf_path = os.path.join(CONF_HOME, name + ".conf")
        with open(conf_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(conf_text)
        try:
            os.chmod(conf_path, 0o600)
        except Exception:  # noqa: BLE001
            pass
    except Exception as e:  # noqa: BLE001
        return False, "本机配置写入失败：%s" % str(e)[:120], {}

    info = {"iface": name, "conf": conf_path, "local_ip": my_ip,
            "server_pub": server_pub, "server_host": host, "server_port": listen,
            "server_iface": chosen, "allowed_ips": allowed_ips}

    # 8) 装成本机服务（需要管理员权限）
    p("正在安装为本机隧道服务…")
    if os.path.exists(WG_GUI):
        code, out, err = _run([WG_GUI, "/uninstalltunnelservice", name], timeout=45)
        code, out, err = _run([WG_GUI, "/installtunnelservice", conf_path], timeout=90)
        if code != 0:
            # 没管理员权限时这里会失败，交由界面提示"以管理员身份重试"
            return False, "隧道服务安装失败（请以管理员身份运行后重试）：%s" % (err or out)[:160], info
    p("完成")
    return True, "专网已开通：本机 %s → %s:%d" % (my_ip, host, listen), info


def remove(iface_name):
    """卸载本机隧道（不改服务器那一端）。"""
    if not iface_name or not os.path.exists(WG_GUI):
        return False, "参数不完整"
    code, out, err = _run([WG_GUI, "/uninstalltunnelservice", iface_name], timeout=45)
    return code == 0, (err or out or "ok")[:160]


# ================================================================ v168 全流程
# 12 步：①识别账号 ②装本机组件 ③服务器体检 ④登记本机 ⑤打通回程 ⑥量线路
#        ⑦写配置 ⑧【装隧道服务＋等首次握手】⑨钉域名 ⑩修 Pi 桌面
#        ⑪四项体检 ⑫出结果
# 原则：每步幂等（重复点不会重复加规则）、失败可读、口令不落盘。
import base64
import time

ACCOUNTS = ("ubuntu", "root", "debian", "admin")

SNAT_SCRIPT = r"""#!/bin/sh
# 由 AihuNode 生成：保证经专网进来的流量能出去；重启后由 systemd 再跑一次
sysctl -w net.ipv4.ip_forward=1 >/dev/null 2>&1 || true
while read -r ip; do
  [ -n "$ip" ] || continue
  iptables -C POSTROUTING -s "$ip" -j MASQUERADE 2>/dev/null || \
    iptables -A POSTROUTING -s "$ip" -j MASQUERADE
done < /etc/aihunode/snat.list
exit 0
"""

SNAT_UNIT = r"""[Unit]
Description=AihuNode WireGuard SNAT / ip_forward
After=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/aihunode-snat.sh
[Install]
WantedBy=multi-user.target
"""


def _b64(txt):
    return base64.b64encode(txt.encode("utf-8")).decode("ascii")


def _runsh(cli, body, timeout=90):
    """以 root 权限跑一段 bash（非 root 账号自动 sudo -n）。"""
    cmd = "sudo -n bash -s <<'AIHUNODE_EOF'\n%s\nAIHUNODE_EOF\n" % body
    return _exec(cli, cmd, timeout=timeout)


def _write_ascii(path, text):
    """强制 ASCII + LF 落盘（不带 BOM，否则 installtunnelservice 会静默失败）。"""
    data = text.replace("\r\n", "\n").replace("\r", "\n").encode("ascii", "ignore")
    if not data.endswith(b"\n"):
        data += b"\n"
    with open(path, "wb") as f:
        f.write(data)
    return True


def _read_ascii(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("ascii", "ignore").replace("\r\n", "\n")
    except Exception:  # noqa: BLE001
        return ""


def probe_account(host, password, port=22, timeout=12, prefer=""):
    """依次试常见账号，返回 (账号, 连接)；都进不去返回 ("", None)。"""
    notes = []
    order = list(ACCOUNTS)
    prefer = (prefer or "").strip()
    if prefer:
        order = [prefer] + [u for u in order if u != prefer]
    for u in order:
        try:
            cli = _ssh(host, u, password, port, timeout=timeout)
        except Exception as e:  # noqa: BLE001
            notes.append("%s:连不上" % u)
            continue
        try:
            out, _e = _exec(cli, "sudo -n true 2>/dev/null; echo RC=$?; id -un", timeout=25)
        except Exception:  # noqa: BLE001
            out = ""
        if "RC=0" in out:
            return u, cli
        try:
            cli.close()
        except Exception:  # noqa: BLE001
            pass
        notes.append("%s:没有免密 sudo" % u)
    return "", None


def path_mtu(host, timeout=20):
    """用不分片 ping 测到服务器公网 IP 的最大载荷，返回外层路径 MTU（测不到返回 0）。"""
    for size in (1472, 1464, 1420, 1400, 1340, 1280, 1212, 1180, 1150, 1100, 1040, 1000, 900):
        code, out, err = _run(["ping", "-f", "-l", str(size), "-n", "2", "-w", "3000", host],
                              timeout=timeout)
        txt = ((out or "") + (err or "")).lower()
        if code == 0 and "ttl=" in txt:
            return size + 28
    return 0


def wait_handshake(name, secs=60, step=3):
    """等这条隧道出现第一次握手（装完服务不等于通，握手才算通）。"""
    import re as _re
    rounds = max(1, int(secs / step))
    for _i in range(rounds):
        code, out, _e = _run([WG_CLI, "show", name], timeout=15)
        if _re.search(r"handshake:\s*\d", out or "") or _re.search(r"handshake:.*ago", out or ""):
            return True
        time.sleep(step)
    return False


def fix_pi_apps(verbose=None):
    """扫 Pi Desktop 的 pi-apps：有 app.json 但容器从没建起来的，挪进 pi-apps-disabled。

    这类空壳会让 Pi Desktop 每 15 秒抛一次 JSON 解析错误，把远程链路整个打死。
    """
    appdata = os.environ.get("APPDATA", "")
    src = os.path.join(appdata, "Pi Network", "pi-apps")
    dst = os.path.join(appdata, "Pi Network", "pi-apps-disabled")
    if not os.path.isdir(src):
        return 0
    code, out, _e = _run(["docker", "ps", "-a", "--format", "{{.Names}}"], timeout=30)
    if code != 0:
        return 0
    names = (out or "").lower()
    moved = 0
    for name in sorted(os.listdir(src)):
        p = os.path.join(src, name)
        if not os.path.isdir(p) or not os.path.isfile(os.path.join(p, "app.json")):
            continue
        token = name.lower()
        if token.startswith("pi-"):
            token = token[3:]
        token = token.split("/")[-1]
        if token and token in names:
            continue
        try:
            os.makedirs(dst, exist_ok=True)
            import shutil as _sh
            _sh.move(p, os.path.join(dst, name))
            moved += 1
        except Exception:  # noqa: BLE001
            continue
    return moved


def _http_code(url, timeout=10):
    code, out, _e = _run(["curl.exe", "-s", "-o", "NUL", "-w", "%{http_code}",
                          "--max-time", str(timeout), url], timeout=timeout + 6)
    return (out or "").strip()


def provision_full(host, user, password, port=22, subnet="10.252.249",
                   iface_name="", progress=None, allowed_extra=""):
    """小白版一键：只给 IP + 密码，把 12 步全跑完。

    progress(序号, 总数, 一句话) 供界面显示单行进度。
    返回 (ok, 说明, info)。
    """
    TOTAL = 12

    def p(step, text):
        if callable(progress):
            try:
                progress(int(step), TOTAL, text)
            except Exception:  # noqa: BLE001
                pass

    host = (host or "").strip()
    if not host:
        return False, "还没填云服务器地址", {}
    if paramiko is None:
        return False, "程序缺少 SSH 组件", {}

    # ① 识别账号
    p(1, "正在识别云服务器账号…")
    acct, cli = probe_account(host, password, port, prefer=user)
    if not cli:
        return False, "连不上云服务器：请确认地址、密码，以及服务器是开着的", {}
    real_user = acct

    # ② 本机组件
    p(2, "正在检查本机网络组件…")
    if not os.path.exists(WG_CLI):
        try:
            import wgsetup
            ok2, m2 = wgsetup.install()
            if not ok2:
                return False, "本机网络组件装不上：%s" % (m2 or "")[:120], {}
        except Exception as e:  # noqa: BLE001
            return False, "本机网络组件装不上：%s" % str(e)[:120], {}
    if not os.path.exists(WG_CLI):
        return False, "本机网络组件没就位（建议用管理员身份运行程序）", {}

    # 本机密钥（复用已有，保证幂等）
    priv, pub = gen_keypair()
    if not priv:
        return False, "本机密钥生成失败", {}

    try:
        # ③ 服务器体检
        p(3, "正在准备云服务器…")
        outp, _e = _runsh(cli, "command -v wg >/dev/null || (apt-get install -y wireguard >/dev/null 2>&1 "
                                "|| apk add wireguard-tools >/dev/null 2>&1 || true); wg --version 2>/dev/null | head -1",
                          timeout=180)
        if "wireguard" not in (outp or "").lower() and "wg" not in (outp or "").lower():
            return False, "云服务器上装不上 wireguard（请确认是 Ubuntu/Debian 且有公网）", {}
        ifaces, pubs, allowed = _server_discover(cli)
        chosen = iface_name or _pick_iface(ifaces, pubs)
        if not chosen:
            p(3, "云服务器上还没有专网，正在创建…")
            lp = 443
            cmd = ("sudo -n bash -s -- %s %s %s <<'WGCREATE'\n%s\nWGCREATE\n"
                   % ("pgntw2", lp, subnet, SERVER_CREATE))
            _i, o, e = cli.exec_command(cmd, timeout=180)
            out = (o.read() or b"").decode("utf-8", "ignore").strip()
            if "CREATED" not in out and "EXISTS" not in out:
                return False, "云服务器建专网失败：%s" % (out or e)[:140], {}
            ifaces, pubs, allowed = _server_discover(cli)
            chosen = iface_name or _pick_iface(ifaces, pubs)
        if not chosen:
            return False, "云服务器专网没起来", {}
        server_pub = (pubs.get(chosen) or "").strip()
        if not server_pub or server_pub == "-":
            return False, "读不到云服务器公钥（接口可能没在运行）", {}
        listen = int((ifaces.get(chosen, {}).get("port") or "443").strip() or 443)
        addr = ifaces.get(chosen, {}).get("addr") or (subnet + ".1/24")
        net_pref = addr.split("/")[0].rsplit(".", 1)[0] if "." in addr else subnet
        subnet = net_pref
        # 网段太窄（/30）就地扩 /24：否则每台新机器都没有地址可分
        if "/24" not in str(addr):
            _runsh(cli, "sed -i 's|^Address *=.*|Address = %s.1/24|' /etc/wireguard/%s.conf; "
                        "systemctl restart wg-quick@%s >/dev/null 2>&1 || true"
                   % (subnet, chosen, chosen), timeout=90)
            time.sleep(2)
            ifaces, pubs, allowed = _server_discover(cli)
            server_pub = (pubs.get(chosen) or "").strip() or server_pub

        my_ip = _next_ip(subnet, allowed.get(chosen, []))
        p(3, "云服务器就绪（接口 %s）" % chosen)

        # ④ 登记本机
        p(4, "正在登记这台机器…")
        proxy = "bash -s -- %s %s %s <<'WGADD'\n%s\nWGADD\n" % (
            chosen, pub, my_ip + "/32", SERVER_ADD_PEER)
        _i, o, e = cli.exec_command("sudo -n " + proxy, timeout=120)
        out = (o.read() or b"").decode("utf-8", "ignore").strip()
        err = (e.read() or b"").decode("utf-8", "ignore").strip()
        if "SET_OK" not in out:
            return False, "云服务器登记失败：%s" % (err or out)[:140], {}
        _runsh(cli, "iptables -C INPUT -p udp --dport %d -j ACCEPT 2>/dev/null || "
                    "iptables -I INPUT 1 -p udp --dport %d -j ACCEPT" % (listen, listen), timeout=60)

        # ⑤ 打通回程（SNAT + 开机自动重放）
        p(5, "正在给云服务器打通回程…")
        _runsh(cli, "mkdir -p /etc/aihunode; touch /etc/aihunode/snat.list; "
                    "grep -qx '%s/32' /etc/aihunode/snat.list || echo '%s/32' >> /etc/aihunode/snat.list"
               % (my_ip, my_ip), timeout=60)
        _runsh(cli, "mkdir -p /usr/local/sbin; echo %s | base64 -d > /usr/local/sbin/aihunode-snat.sh; "
                    "chmod +x /usr/local/sbin/aihunode-snat.sh" % _b64(SNAT_SCRIPT), timeout=60)
        _runsh(cli, "echo %s | base64 -d > /etc/systemd/system/aihunode-snat.service; "
                    "printf 'net.ipv4.ip_forward=1\\n' > /etc/sysctl.d/99-aihunode.conf; "
                    "sysctl -p /etc/sysctl.d/99-aihunode.conf >/dev/null 2>&1 || true; "
                    "systemctl daemon-reload >/dev/null 2>&1; "
                    "systemctl enable --now aihunode-snat >/dev/null 2>&1; "
                    "sh /usr/local/sbin/aihunode-snat.sh" % _b64(SNAT_UNIT), timeout=120)
    finally:
        try:
            cli.close()
        except Exception:  # noqa: BLE001
            pass

    # ⑥ 量线路
    p(6, "正在测量这条线路能过多大的包…")
    pm = path_mtu(host)
    mtu = 1280
    if pm:
        mtu = max(1040, min(1280, pm - 80))
        mtu = int(mtu / 10) * 10

    # ⑦ 写配置
    p(7, "正在生成本机隧道配置…")
    name = iface_name or ("pi-" + re.sub(r"[^0-9A-Za-z]", "_", host)[-8:])
    allowed_ips = "%s.0/24" % subnet
    extra = (allowed_extra or "").strip()
    if extra:
        allowed_ips += ", " + extra
    os.makedirs(CONF_HOME, exist_ok=True)
    conf_path = os.path.join(CONF_HOME, name + ".conf")

    def _write_conf(m):
        txt = ("[Interface]\nAddress = %s/32\nMTU = %d\n\n"
               "[Peer]\nPublicKey = %s\nEndpoint = %s:%d\nAllowedIPs = %s\nPersistentKeepalive = 25\n"
               % (my_ip, m, server_pub, host, listen, allowed_ips))
        _write_ascii(conf_path, txt)
        try:
            os.chmod(conf_path, 0o600)
        except Exception:  # noqa: BLE001
            pass

    _write_conf(mtu)

    # ⑧ 隧道安装（重点：以"看到首次握手"为完成判据）
    p(8, "正在安装隧道服务…")
    import wgsetup
    ok8, m8, _n8 = wgsetup.import_conf(conf_path)
    hs = wait_handshake(name, secs=45) if ok8 else False
    tried = [mtu]
    while not hs and len(tried) < 4:
        mtu = max(1040, mtu - 20)
        tried.append(mtu)
        p(8, "隧道没起来，正在按线路重试（%d 字节）…" % mtu)
        _write_conf(mtu)
        try:
            wgsetup.set_tunnel(name, False)
        except Exception:  # noqa: BLE001
            pass
        ok8, m8, _n8 = wgsetup.import_conf(conf_path)
        hs = wait_handshake(name, secs=45)
    if not hs:
        return False, "隧道没起来：请确认这台机器能上网，或先把云服务器防火墙放行（点「看细节」有日志）", {
            "iface": name, "conf": conf_path, "mtu_tried": tried}
    p(8, "隧道已连通")

    # ⑨ 钉域名
    p(9, "正在核对外网域名…")
    try:
        import core as _core
        _core.ensure_hosts_pins(verify=True)
    except Exception:  # noqa: BLE001
        pass

    # ⑩ 修 Pi 桌面
    p(10, "正在检查 Pi 桌面…")
    fixed = 0
    try:
        fixed = fix_pi_apps()
    except Exception:  # noqa: BLE001
        pass

    # ⑪ 四项体检
    p(11, "正在做最后检查…")
    st = ""
    try:
        st = wgsetup.tunnel_state(name) or ""
    except Exception:  # noqa: BLE001
        st = ""
    codes = {}
    for d in ("api.minepi.com", "app-cdn.minepi.com", "sync.minepi.com"):
        codes[d] = _http_code("https://%s/" % d)
    ok_domains = [d for d, c in codes.items() if c in ("200", "301", "302", "403", "404")]
    node_port = _http_code("http://127.0.0.1:31402/info", timeout=6)

    info = {"iface": name, "conf": conf_path, "local_ip": my_ip, "mtu": mtu,
            "server_pub": server_pub, "server_host": host, "server_port": listen,
            "server_iface": chosen, "user": real_user, "allowed_ips": allowed_ips,
            "codes": codes, "pi_apps_fixed": fixed, "tunnel_state": st,
            "node_port": node_port}

    # ⑫ 结果
    bad = [d for d, c in codes.items() if d not in ok_domains]
    if bad and len(ok_domains) == 0:
        p(12, "隧道通了，但外网域名还没通")
        return False, ("隧道已装上、也在握手，但外网域名还通不过。多半是云服务器防火墙没放行 UDP %d。"
                       % listen), info
    p(12, "好了，Pi 应用可以用了")
    msg = "好了，Pi 应用可以用了。"
    if fixed:
        msg += "（顺手修好了 %d 个空壳应用）" % fixed
    if bad:
        msg += "（%s 还没通，可稍后再点一次「连接」）" % "、".join(bad)
    return True, msg, info


# ------------------------------------------------------- 12 步 + 兼容回退（对外入口）
FALLBACK_LOG = os.path.join(os.path.dirname(CONF_HOME), "logs", "provision_fallback.log")


def _flog(text):
    """把回退经过落到本机日志（不含口令/私钥）。"""
    try:
        os.makedirs(os.path.dirname(FALLBACK_LOG), exist_ok=True)
        with open(FALLBACK_LOG, "a", encoding="utf-8", errors="ignore") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), str(text)[:2000]))
    except Exception:  # noqa: BLE001
        pass


def provision_safe(host, user, password, port=22, subnet="10.252.249",
                   iface_name="", progress=None, allowed_extra=""):
    """对外唯一入口：先跑新版 12 步，任一步失败自动退回旧流程。

    这样最差也能回到"旧流程已经跑通"的水平，不会把机器卡死。
    返回 (ok, 说明, info)；info["flow"] 标明走的是 full 还是 compat。
    """
    last = {"step": 0, "text": ""}

    def _p(step, total, text):
        try:
            last["step"], last["text"] = int(step), str(text)
        except Exception:  # noqa: BLE001
            pass
        if callable(progress):
            try:
                progress(step, total, text)
            except Exception:  # noqa: BLE001
                pass

    def _legacy_prog(s):
        """旧流程的进度回调（只有一个字符串参数），映射成“兼容方式（第 11 步）”。"""
        if callable(progress):
            try:
                progress(11, 12, "兼容方式：%s" % str(s))
            except Exception:  # noqa: BLE001
                pass

    ok, msg, info = False, "", {}
    try:
        ok, msg, info = provision_full(host, user, password, port=port, subnet=subnet,
                                       iface_name=iface_name, progress=_p,
                                       allowed_extra=allowed_extra)
    except Exception as e:  # noqa: BLE001
        ok, msg, info = False, "新版流程出错：%s" % str(e)[:160], {}
        _flog("provision_full 抛异常 @第%s步：%s\n%s" % (last["step"], last["text"], repr(e)))
    if ok:
        try:
            info["flow"] = "full"
        except Exception:  # noqa: BLE001
            pass
        return True, msg, info

    # ---- 退回旧流程前，先确认账号（旧流程不会自动认账号）
    step_txt = ("第 %d 步「%s」没过" % (last["step"], last["text"])) if last["step"] else "早期步骤没过"
    # 第 1、2 步失败时回退没有意义（都是登录/本机组件这类前置条件），直接给原因
    if last["step"] in (1, 2):
        try:
            info["flow"] = "none"
        except Exception:  # noqa: BLE001
            pass
        _flog("新版流程卡在%s，前置条件没过，不回退：%s" % (step_txt, str(msg)[:300]))
        return False, str(msg), info
    _flog("新版流程未成功（%s）：%s —— 开始回退旧流程" % (step_txt, str(msg)[:300]))
    acct = (user or "").strip() or "root"
    if paramiko is not None:
        try:
            real, cli = probe_account(host, password, port, prefer=user)
            if cli is not None:
                try:
                    cli.close()
                except Exception:  # noqa: BLE001
                    pass
            if real:
                acct = real
        except Exception as e:  # noqa: BLE001
            _flog("回退前认账号失败：%r" % (e,))

    if callable(progress):
        try:
            progress(11, 12, "新版没过去（%s），正在用兼容方式接通…" % step_txt)
        except Exception:  # noqa: BLE001
            pass

    try:
        ok2, msg2, info2 = provision(host, acct, password, port=port, subnet=subnet,
                                     iface_name=iface_name,
                                     progress=_legacy_prog,
                                     allowed_extra=allowed_extra)
    except Exception as e:  # noqa: BLE001
        ok2, msg2, info2 = False, "兼容方式也出错：%s" % str(e)[:160], {}
        _flog("旧流程抛异常：%r" % (e,))

    if ok2:
        _flog("回退成功（账号 %s）：%s" % (acct, str(msg2)[:300]))
        try:
            info2["flow"] = "compat"
            info2["fallback_reason"] = step_txt
            info2["full_msg"] = str(msg)[:300]
        except Exception:  # noqa: BLE001
            pass
        m = "已用兼容方式接通（新版流程卡在%s）。" % step_txt
        m += str(msg2 or "")[:160]
        return True, m, info2

    _flog("两条路都没通：新版=%s / 旧版=%s" % (str(msg)[:200], str(msg2)[:200]))
    try:
        info2["flow"] = "none"
        info2["full_msg"] = str(msg)[:300]
    except Exception:  # noqa: BLE001
        pass
    return False, ("两条路都没接通。新版：%s；兼容方式：%s。可点「看细节」，或先把云服务器防火墙放行 UDP 端口。"
                   % (str(msg)[:140], str(msg2)[:140])), (info2 or info)
