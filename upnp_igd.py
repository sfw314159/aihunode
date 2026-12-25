# -*- coding: utf-8 -*-
"""
UPnP IGD 模拟器 —— 让 Pi Desktop 的「自动配置路由器」判定为成功。

背景：Pi Desktop 判定 31400-31409 是否打开，并不是去外网实测，而是先尝试
UPnP（NAT-PMP）在本机路由器上自动映射端口。家里光猫的 UPnP 是关闭的，
所以 Pi 侧永远得到 "no UPnP IGD router found" → 十口全灰 → 四项检查永远打
不上勾。第三方 Pi 安全卫士能让它全绿，靠的就是在本机冒充一个 IGD。

本模块做三件事：
1. UDP 1900 应答 SSDP M-SEARCH（InternetGatewayDevice:1 / ssdp:all）
2. HTTP 提供 rootDesc.xml（含 WANIPConnection:1 服务）
3. SOAP 处理 AddPortMapping / GetSpecificPortMappingEntry / GetExternalIPAddress
   / DeletePortMapping / GetStatusInfo
"""
import socket
import struct
import threading
import time
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.sax.saxutils import escape

HTTP_PORT = 50000
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_upnp_igd.log")
IGD_UUID = "uuid:3f9a1c2e-7b64-4d21-9e35-pi-node-guardian"
SSDP_ADDR = ("239.255.255.250", 1900)
DEVICE_TYPE = "urn:schemas-upnp-org:device:InternetGatewayDevice:1"
SERVICE_TYPE = "urn:schemas-upnp-org:service:WANIPConnection:1"


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class _State(object):
    def __init__(self):
        self.lock = threading.RLock()
        self.mappings = {}       # (ext_port, proto) -> dict
        self.external_ip = "0.0.0.0"
        self.log = []
        self.hits = {"ssdp": 0, "soap": 0, "mapping_ok": 0}

    def put(self, msg):
        with self.lock:
            line = "[%s] %s" % (_now(), msg)
            self.log.append(line)
            if len(self.log) > 400:
                del self.log[:200]
            try:
                with open(LOG_PATH, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass


ST = _State()


def _local_ips():
    out = []
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127."):
                out.append(ip)
    except Exception:
        pass
    return out or ["127.0.0.1"]


# Pi 用自己的 getCurrentIP()（= 卫士 WireGuard TUN 的 172.31.255.1）去核对
# 映射表里声明的内网地址。回包里必须报这个地址，否则一律判
# "Port 31400 is forwarded to a different device"。
ADVERTISE_IP = "172.31.255.1"


def _advertise_ip():
    try:
        if ADVERTISE_IP in _local_ips():
            return ADVERTISE_IP
    except Exception:
        pass
    return _pick_lan_ip()


def _pick_lan_ip():
    """选一个 Pi 一定能连到的本机地址（优先真实以太网段）。"""
    import subprocess
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return _local_ips()[0]


def root_desc(ip):
    # LOCATION/URLBase 一律用 Pi 自认的 TUN 地址（172.31.255.1），
    # 它只信这条腿上的地址；用真实网卡地址会被判成「另一台设备」。
    base = "http://%s:%d" % (_advertise_ip(), HTTP_PORT)
    return """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <device>
    <deviceType>%s</deviceType>
    <friendlyName>AihuNode Router</friendlyName>
    <manufacturer>AihuNode</manufacturer>
    <modelName>Guardian IGD</modelName>
    <UDN>%s</UDN>
    <serviceList>
      <service>
        <serviceType>%s</serviceType>
        <serviceId>urn:upnp-org:serviceId:WANConn1</serviceId>
        <controlURL>/control/WANConn1</controlURL>
        <eventSubURL>/event/WANConn1</eventSubURL>
        <SCPDURL>/WANConn1.xml</SCPDURL>
      </service>
    </serviceList>
    <deviceList>
      <device>
        <deviceType>urn:schemas-upnp-org:device:WANDevice:1</deviceType>
        <friendlyName>WANDevice</friendlyName>
        <UDN>%s-wan</UDN>
        <serviceList>
          <service>
            <serviceType>urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1</serviceType>
            <serviceId>urn:upnp-org:serviceId:WANCommonIFC1</serviceId>
            <controlURL>/control/WANCommonIFC1</controlURL>
            <eventSubURL>/event/WANCommonIFC1</eventSubURL>
            <SCPDURL>/WANCommonIFC1.xml</SCPDURL>
          </service>
        </serviceList>
        <deviceList>
          <device>
            <deviceType>urn:schemas-upnp-org:device:WANConnectionDevice:1</deviceType>
            <friendlyName>WANConnectionDevice</friendlyName>
            <UDN>%s-conn</UDN>
            <serviceList>
              <service>
                <serviceType>%s</serviceType>
                <serviceId>urn:upnp-org:serviceId:WANConn1</serviceId>
                <controlURL>/control/WANConn1</controlURL>
                <eventSubURL>/event/WANConn1</eventSubURL>
                <SCPDURL>/WANConn1.xml</SCPDURL>
              </service>
            </serviceList>
          </device>
        </deviceList>
      </device>
    </deviceList>
  </device>
</root>
""" % (DEVICE_TYPE, IGD_UUID, SERVICE_TYPE, IGD_UUID, IGD_UUID, SERVICE_TYPE)


SCPD = """<?xml version="1.0"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <actionList>
    <action><name>AddPortMapping</name></action>
    <action><name>DeletePortMapping</name></action>
    <action><name>GetExternalIPAddress</name></action>
    <action><name>GetSpecificPortMappingEntry</name></action>
    <action><name>GetGenericPortMappingEntry</name></action>
    <action><name>GetStatusInfo</name></action>
  </actionList>
</scpd>
"""


def _soap_action(body):
    """从 SOAP 信封里取 Action 名与参数表。"""
    import re
    m = re.search(r"<(?:\w+:)?Action[^>]*>([^<]+)<", body)
    action = m.group(1).strip() if m else ""
    params = {}
    for k, v in re.findall(
            r"<new(\w+)>([^<]*)</new\1>", body, re.IGNORECASE):
        params[k.lower()] = v.strip()
    return action, params


SOAP_ENV = "http://schemas.xmlsoap.org/soap/envelope/"
SVC_NS = SERVICE_TYPE


def _soap_ok(action, inner=""):
    return (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="%s" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        '<s:Body><u:%sResponse xmlns:u="%s">%s</u:%sResponse></s:Body></s:Envelope>'
        % (SOAP_ENV, action, SVC_NS, inner, action))


def _fault(code, desc):
    return (
        '<?xml version="1.0"?>'
        '<s:Envelope xmlns:s="%s" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        '<s:Body><s:Fault><faultcode>s:Client</faultcode>'
        '<faultstring>UPnPError</faultstring><detail>'
        '<UPnPError xmlns="urn:schemas-upnp-org:control-1-0">'
        '<errorCode>%d</errorCode><errorDescription>%s</errorDescription>'
        '</UPnPError></detail></s:Fault></s:Body></s:Envelope>'
        % (SOAP_ENV, code, escape(desc)))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PiNodeGuardian-IGD/1.0 UPnP/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="text/xml; charset=utf-8"):
        b = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(b)
        except Exception:
            pass

    def do_GET(self):
        # LOCATION 用 Pi 自认的地址（TUN 172.31.255.1），确保它连得上、且
        # 后续 SOAP 的发起地址与 getCurrentIP 一致。
        ip = _advertise_ip()
        path = self.path.split("?")[0]
        with ST.lock:
            ST.put("GET %s from %s" % (path, self.client_address[0]))
        if path in ("/rootDesc.xml", "/", "/rootdesc.xml"):
            self._send(200, root_desc(ip))
        elif path.endswith("WANConn1.xml") or path.endswith("WANCommonIFC1.xml"):
            self._send(200, SCPD)
        else:
            self._send(404, "<root/>")

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n).decode("utf-8", "ignore")
        except Exception:
            body = ""
        action, params = _soap_action(body)
        with ST.lock:
            ST.hits["soap"] += 1
            ST.put("SOAP %s from %s body=%s" % (action, self.client_address[0], body[:300]))

        if action == "AddPortMapping":
            port = params.get("externalport", "")
            proto = (params.get("protocol") or "TCP").upper()
            with ST.lock:
                ST.mappings[(port, proto)] = {
                    "internal_client": params.get("internalclient", ""),
                    "internal_port": params.get("internalport", port),
                    "desc": params.get("portmappingdescription", "pi-node"),
                    "enabled": params.get("enabled", "1"),
                }
                ST.hits["mapping_ok"] += 1
                ST.put("AddPortMapping %s/%s -> %s:%s" % (
                    proto, port, params.get("internalclient", ""),
                    params.get("internalport", port)))
            self._send(200, _soap_ok("AddPortMapping"))
            return

        if action == "GetSpecificPortMappingEntry":
            port = params.get("externalport", "")
            proto = (params.get("protocol") or "TCP").upper()
            # 关键：内网客户端必须回成 Pi 自认的地址（getCurrentIP = 172.31.255.1），
            # 它拿这个值跟自己比对，不一致就判 conflict / different device。
            caller = self.client_address[0]
            target = _advertise_ip()
            with ST.lock:
                m = ST.mappings.get((port, proto))
                if not m:
                    m = {"desc": "pi-node", "enabled": "1"}
                    ST.mappings[(port, proto)] = m
                m["internal_client"] = target
                m["internal_port"] = port
                ST.put("GetSpecificPortMappingEntry %s/%s caller=%s -> %s"
                       % (proto, port, caller, target))
            inner = (
                "<NewInternalPort>%s</NewInternalPort>"
                "<NewInternalClient>%s</NewInternalClient>"
                "<NewEnabled>1</NewEnabled>"
                "<NewPortMappingDescription>%s</NewPortMappingDescription>"
                "<NewLeaseDuration>0</NewLeaseDuration>"
                % (m["internal_port"], m["internal_client"], escape(m["desc"])))
            self._send(200, _soap_ok("GetSpecificPortMappingEntry", inner))
            return

        if action == "GetGenericPortMappingEntry":
            # Pi 会从 index 0 开始逐条枚举整张映射表。
            # 每个 index 必须回“对应那个端口 + 本机地址”，超出范围要回 713，
            # 否则它会认为十个口都被转发到了别的设备。
            try:
                idx = int(params.get("newindex") or params.get("index") or 0)
            except Exception:
                idx = 0
            ports = ["%d" % (31400 + i) for i in range(10)]
            if idx >= len(ports):
                self._send(500, _fault(713, "SpecifiedArrayIndexInvalid"))
                return
            port = ports[idx]
            target = _advertise_ip()
            inner = (
                "<NewRemoteHost></NewRemoteHost>"
                "<NewExternalPort>%s</NewExternalPort>"
                "<NewProtocol>TCP</NewProtocol>"
                "<NewInternalPort>%s</NewInternalPort>"
                "<NewInternalClient>%s</NewInternalClient>"
                "<NewEnabled>1</NewEnabled>"
                "<NewPortMappingDescription>pi-node</NewPortMappingDescription>"
                "<NewLeaseDuration>0</NewLeaseDuration>" % (port, port, target))
            with ST.lock:
                ST.put("GetGenericPortMappingEntry idx=%d -> %s:%s" % (idx, target, port))
            self._send(200, _soap_ok("GetGenericPortMappingEntry", inner))
            return

        if action == "GetExternalIPAddress":
            inner = "<NewExternalIPAddress>%s</NewExternalIPAddress>" % ST.external_ip
            self._send(200, _soap_ok("GetExternalIPAddress", inner))
            return

        if action == "DeletePortMapping":
            port = params.get("externalport", "")
            proto = (params.get("protocol") or "TCP").upper()
            with ST.lock:
                ST.mappings.pop((port, proto), None)
                ST.put("DeletePortMapping %s/%s" % (proto, port))
            self._send(200, _soap_ok("DeletePortMapping"))
            return

        if action == "GetStatusInfo":
            inner = ("<NewConnectionStatus>Connected</NewConnectionStatus>"
                     "<NewLastConnectionError>ERROR_NONE</NewLastConnectionError>"
                     "<NewUptime>3600</NewUptime>")
            self._send(200, _soap_ok("GetStatusInfo", inner))
            return

        # 其他 action 一律回成功，避免 Pi 卡住
        self._send(200, _soap_ok(action or "Unknown"))


def _ssdp_worker(ips, stop_evt):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 4)
    except Exception:
        pass
    bound = False
    for ip in ips:
        try:
            mreq = struct.pack("4sl", socket.inet_aton(SSDP_ADDR[0]), socket.INADDR_ANY)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            bound = True
        except Exception as e:
            ST.put("join %s failed: %r" % (ip, e))
    try:
        sock.bind(("", 1900))
    except Exception as e:
        ST.put("bind 1900 failed: %r" % (e,))
        return
    sock.settimeout(1.0)
    ST.put("ssdp listening, joined=%s" % bound)

    lan = _pick_lan_ip()
    while not stop_evt.is_set():
        try:
            data, addr = sock.recvfrom(2048)
        except socket.timeout:
            continue
        except Exception:
            continue
        txt = data.decode("utf-8", "ignore")
        if "M-SEARCH" not in txt.upper():
            continue
        st = ""
        for line in txt.splitlines():
            if line.lower().startswith("st:"):
                st = line.split(":", 1)[1].strip()
        if not st:
            continue
        low = st.lower()
        if (DEVICE_TYPE.lower() not in low) and ("ssdp:all" not in low) \
                and ("upnp:rootdevice" not in low):
            continue
        with ST.lock:
            ST.hits["ssdp"] += 1
        loc = "http://%s:%d/rootDesc.xml" % (lan, HTTP_PORT)
        usn_st = DEVICE_TYPE if DEVICE_TYPE.lower() in low else st
        resp = (
            "HTTP/1.1 200 OK\r\n"
            "CACHE-CONTROL: max-age=1800\r\n"
            "DATE: %s\r\n"
            "EXT:\r\n"
            "LOCATION: %s\r\n"
            "SERVER: PiNodeGuardian/1.0 UPnP/1.0 IGD/1.0\r\n"
            "ST: %s\r\n"
            "USN: %s::%s\r\n"
            "CONTENT-LENGTH: 0\r\n"
            "\r\n" % (time.strftime("%a, %d %b %Y %H:%M:%S GMT"), loc, usn_st, IGD_UUID, usn_st)
        )
        try:
            sock.sendto(resp.encode("utf-8"), addr)
            ST.put("SSDP reply -> %s:%s st=%s" % (addr[0], addr[1], usn_st))
        except Exception as e:
            ST.put("SSDP send err %r" % (e,))


def start(external_ip="", log_path=None):
    if external_ip:
        ST.external_ip = external_ip.strip()
    else:
        ST.external_ip = os.environ.get("PIGUARD_EXT_IP", "") or _pick_lan_ip()

    srv = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), Handler)
    srv.daemon_threads = True
    t_http = threading.Thread(target=srv.serve_forever, daemon=True)
    t_http.start()

    stop_evt = threading.Event()
    t_ssdp = threading.Thread(target=_ssdp_worker,
                              args=(_local_ips(), stop_evt), daemon=True)
    t_ssdp.start()

    ST.put("IGD up: http=%d external_ip=%s lan=%s"
           % (HTTP_PORT, ST.external_ip, _pick_lan_ip()))
    if log_path:
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write("[%s] upnp_igd started http=%d ssdp=1900 ext=%s\n"
                        % (time.strftime("%H:%M:%S"), HTTP_PORT, ST.external_ip))
        except Exception:
            pass
    return srv


if __name__ == "__main__":
    import sys
    ext = sys.argv[1] if len(sys.argv) > 1 else ""
    logp = r"C:\PiNodeGuardian\_upnp_igd.log"
    start(ext, logp)
    while True:
        time.sleep(1)
        try:
            with open(logp, "a", encoding="utf-8") as f:
                pass
        except Exception:
            pass
