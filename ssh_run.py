# -*- coding: utf-8 -*-
"""在云服务器 43.160.249.24 上执行一条命令并打印输出。用法：python ssh_run.py "<cmd>" """
import sys, paramiko

HOST, USER, PWD = "43.160.249.24", "root", __import__("os").environ.get("PI_SRV_PWD", "")
cmd = sys.argv[1]

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PWD, timeout=15, banner_timeout=20, auth_timeout=20)
t = c.get_transport().open_session()
t.get_pty()
t.exec_command(cmd)
buf = b""
while True:
    if t.recv_ready():
        buf += t.recv(65536)
    elif t.exit_status_ready():
        while t.recv_ready():
            buf += t.recv(65536)
        break
print(buf.decode("utf-8", "ignore"))
print("EXIT=%s" % t.recv_exit_status())
c.close()
