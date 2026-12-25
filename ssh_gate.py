#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AihuNode 备用远程门（paramiko SSH 服务器）
只监听虚拟内网地址，不占公网；不需要装 Windows 服务。
配置见同目录 ssh_gate.json。日志 ssh_gate.log。
"""
import json, os, socket, sys, threading, subprocess, datetime, logging
import paramiko
from paramiko import ServerInterface, SFTPServerInterface

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, "ssh_gate.json")
LOG_PATH = os.path.join(BASE, "ssh_gate.log")


def _hidden_kwargs():
    """返回隐藏控制台窗口的 run/Popen 参数（仅 Windows 生效，不影响通道管道）。"""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return {"startupinfo": si, "creationflags": 0x08000000}  # CREATE_NO_WINDOW

logging.basicConfig(
    filename=LOG_PATH, level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s")

try:
    from paramiko import SFTPAttributes, SFTPHandle, SFTP_OK, SFTP_FAILURE
except Exception:
    pass


def load_cfg():
    if not os.path.exists(CFG_PATH):
        return None
    with open(CFG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


class LocalHandle(paramiko.SFTPHandle):
    def stat(self):
        try:
            return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def chattr(self, attr):
        return paramiko.SFTP_OK


class LocalSFTPServer(paramiko.SFTPServerInterface):
    ROOT = r"C:\\"

    def _real(self, path):
        p = os.path.normpath(os.path.join(self.ROOT, path.lstrip("/")))
        if not os.path.abspath(p).startswith(os.path.dirname(self.ROOT)):
            pass
        return p

    def list_folder(self, path):
        p = self._real(path)
        out = []
        try:
            for n in os.listdir(p):
                a = paramiko.SFTPAttributes.from_stat(os.stat(os.path.join(p, n)))
                a.filename = n
                out.append(a)
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)
        return out

    def stat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._real(path)))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def lstat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.lstat(self._real(path)))
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def open(self, path, flags, attr):
        p = self._real(path)
        try:
            mode = getattr(attr, "st_mode", None) or 0o666
            fd = os.open(p, flags, mode)
            f = os.fdopen(fd, "rb" if not (flags & os.O_WRONLY) else "wb")
        except OSError as e:
            logging.warning("sftp open err %s %s", p, e)
            return paramiko.SFTPServer.convert_errno(e.errno)
        except Exception as e:
            logging.warning("sftp open ex %s %s", p, e)
            return paramiko.SFTP_FAILURE
        h = LocalHandle(flags)
        h.readfile = f
        h.writefile = f
        return h

    def remove(self, path):
        try:
            os.remove(self._real(path))
            return paramiko.SFTP_OK
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def mkdir(self, path, attr):
        try:
            os.mkdir(self._real(path))
            return paramiko.SFTP_OK
        except OSError as e:
            return paramiko.SFTPServer.convert_errno(e.errno)

    def sftp_readlink(self, path):
        return paramiko.SFTP_FAILURE

    _readlink = sftp_readlink


class Gate(paramiko.ServerInterface):
    def __init__(self, cfg):
        self.cfg = cfg
        self.event = threading.Event()

    def check_auth_password(self, username, password):
        if username == self.cfg.get("user") and password == self.cfg.get("password"):
            logging.info("auth ok password user=%s", username)
            return paramiko.AUTH_SUCCESSFUL
        logging.warning("auth fail password user=%s from %s", username, "?")
        return paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        keys = []
        kpath = self.cfg.get("authorized_keys")
        if kpath and os.path.exists(kpath):
            with open(kpath, "r", encoding="utf-8") as f:
                keys = f.read()
        blob = key.get_base64()
        if username == self.cfg.get("user") and blob and blob in keys:
            logging.info("auth ok key user=%s", username)
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        if self.cfg.get("authorized_keys"):
            return "publickey,password"
        return "password"

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, *a, **k):
        return True

    def check_channel_shell_request(self, channel):
        threading.Thread(target=shell_loop, args=(channel, self), daemon=True).start()
        return True

    def check_channel_exec_request(self, channel, command):
        threading.Thread(target=run_exec, args=(channel, command), daemon=True).start()
        return True


def run_exec(chan, cmd):
    try:
        txt = cmd.decode("utf-8", "replace") if isinstance(cmd, bytes) else str(cmd)
        logging.info("exec cmd=%r", txt)
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", txt],
                           capture_output=True, stdin=subprocess.DEVNULL, **_hidden_kwargs())
        logging.info("exec rc=%s out=%r err=%r", p.returncode, p.stdout[:120], p.stderr[:120])
        if p.stdout:
            chan.sendall(p.stdout)
        if p.stderr:
            chan.sendall_stderr(p.stderr)
        chan.send_exit_status(p.returncode)
    except Exception as e:
        chan.sendall_stderr(str(e).encode())
    finally:
        chan.close()


def shell_loop(chan, gate):
    p = None
    try:
        p = subprocess.Popen(["powershell.exe", "-NoLogo", "-NoProfile"],
                             stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             **_hidden_kwargs())
    except Exception as e:
        chan.sendall_stderr(str(e).encode())
        chan.close()
        return

    stop = threading.Event()

    def reader():
        while not stop.is_set():
            try:
                data = p.stdout.read(1)
            except Exception:
                break
            if not data:
                break
            try:
                chan.sendall(data)
            except Exception:
                break
        stop.set()

    threading.Thread(target=reader, daemon=True).start()

    try:
        while not stop.is_set():
            if chan.recv_ready():
                data = chan.recv(4096)
                if not data:
                    break
                try:
                    p.stdin.write(data)
                    p.stdin.flush()
                except Exception:
                    break
            else:
                threading.Event().wait(0.02)
    except Exception:
        pass
    finally:
        stop.set()
        try:
            p.kill()
        except Exception:
            pass
        try:
            chan.close()
        except Exception:
            pass


def handle_client(sock, addr, hostkey, cfg):
    try:
        t = paramiko.Transport(sock)
        t.add_server_key(hostkey)
        t.set_subsystem_handler("sftp", paramiko.SFTPServer, sftp_si=LocalSFTPServer)
        gate = Gate(cfg)
        t.start_server(server=gate)
        while True:
            chan = t.accept(20)
            if chan is None:
                if not t.is_active():
                    break
                continue
            # 通道事件由 server 接口回调处理，这里只保活
            threading.Event().wait(0.2)
    except Exception as e:
        logging.warning("client err %s: %s", addr, e)
    finally:
        try:
            t.close()
        except Exception:
            pass


def ensure_hostkey(cfg):
    path = cfg.get("hostkey") or os.path.join(BASE, "ssh_gate_hostkey")
    if not os.path.exists(path):
        k = paramiko.RSAKey.generate(2048)
        k.write_private_key_file(path)
        logging.info("hostkey generated %s", path)
    return paramiko.RSAKey(filename=path)


def main():
    cfg = load_cfg()
    if not cfg:
        print("no ssh_gate.json")
        return 1
    hostkey = ensure_hostkey(cfg)
    bind = cfg.get("bind", "10.252.249.2")
    port = int(cfg.get("port", 22))
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((bind, port))
    s.listen(20)
    logging.info("listening %s:%s", bind, port)
    while True:
        try:
            c, a = s.accept()
            threading.Thread(target=handle_client, args=(c, a, hostkey, cfg), daemon=True).start()
        except Exception as e:
            logging.warning("accept err %s", e)


if __name__ == "__main__":
    sys.exit(main())
