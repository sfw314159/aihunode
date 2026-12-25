import socket, threading, time, os
TARGET = ("127.0.0.1", 31402)
PORTS = [31400] + list(range(31404, 31410))
LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "portfill.log")

def log(s):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), s))
    except Exception:
        pass

def pump(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d:
                break
            b.sendall(d)
    except Exception:
        pass
    finally:
        for s in (a, b):
            try: s.close()
            except Exception: pass

def serve(p):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("0.0.0.0", p)); s.listen(128); s.settimeout(0.8)
    except Exception as e:
        log("bind %s fail: %s" % (p, e)); return
    log("listen %s ok" % p)
    while True:
        try:
            c, a = s.accept()
        except socket.timeout:
            continue
        except Exception:
            break
        try:
            u = socket.create_connection(TARGET, timeout=3)
        except Exception:
            try: c.close()
            except Exception: pass
            continue
        for x, y in ((c, u), (u, c)):
            t = threading.Thread(target=pump, args=(x, y)); t.daemon = True; t.start()

log("=== portfill start, target %s" % (TARGET,))
for p in PORTS:
    t = threading.Thread(target=serve, args=(p,)); t.daemon = True; t.start()
while True:
    time.sleep(60)
