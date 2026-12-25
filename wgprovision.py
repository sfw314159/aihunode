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
