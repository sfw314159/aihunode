# -*- coding: utf-8 -*-
"""
Pi 交易所账本自动采集器（守护神内置）

原理：官方区块浏览器是纯前端，真正的数据来自 Pi 的 Horizon 开放接口：
    主网    https://api.mainnet.minepi.com
    测试网2 https://api.testnet2.minepi.com
本机直连被按域名（SNI）阻断，故采用：DoH 取真实 IP + 中性 SNI 建 TLS + 正确 Host 头。

产出：
    chain_daily.json          -> 测试网 testnet2（本机节点同步的那本账）
    chain_daily_mainnet.json  -> 主网（全网口径）

用法：
    python pi_ledger.py --net mainnet --days 7
    python pi_ledger.py --net testnet2 --days 30
    python pi_ledger.py --show
"""
import os
import ssl
import json
import time
import gzip
import socket
import datetime
import urllib.request

SNI_FALLBACK = "example.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

NETS = {
    "mainnet": {
        "host": "api.mainnet.minepi.com",
        # 面板主口径：主网是真正有活动的账本，写进 chain_daily.json
        "file": "chain_daily.json",
        "alias": "chain_daily_mainnet.json",
        "label": "主网",
        "ips": ["138.68.27.140", "178.128.176.205", "165.227.58.177", "167.71.158.2"],
    },
    "testnet2": {
        "host": "api.testnet2.minepi.com",
        "file": "chain_daily_testnet2.json",
        "label": "测试网 testnet2",
        "ips": ["146.190.142.113", "137.184.237.179", "137.184.45.226"],
    },
}

_IP_CACHE = {}


# ---------- 网络层 ----------

def doh_ips(host):
    try:
        req = urllib.request.Request(
            "https://1.1.1.1/dns-query?name=%s&type=A" % host,
            headers={"accept": "application/dns-json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.load(r)
        return [a["data"] for a in d.get("Answer", []) if a.get("type") == 1]
    except Exception:
        return []


def ips_for(net):
    host = NETS[net]["host"]
    if host in _IP_CACHE:
        return _IP_CACHE[host]
    ips = doh_ips(host) or list(NETS[net]["ips"])
    _IP_CACHE[host] = ips
    return ips


def http_json(ip, host, path, timeout=25):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    s = socket.create_connection((ip, 443), timeout=timeout)
    try:
        ss = ctx.wrap_socket(s, server_hostname=SNI_FALLBACK)
        ss.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: %s\r\n"
                    "Accept: application/json\r\nAccept-Encoding: gzip\r\n"
                    "Connection: close\r\n\r\n" % (path, host, UA)).encode())
        buf = b""
        while True:
            c = ss.recv(65536)
            if not c:
                break
            buf += c
        ss.close()
    except Exception:
        try:
            s.close()
        except Exception:
            pass
        raise
    head, _, body = buf.partition(b"\r\n\r\n")
    hl = head.lower()
    if b"transfer-encoding: chunked" in hl:
        out, rest = b"", body
        while True:
            i = rest.find(b"\r\n")
            if i < 0:
                break
            try:
                n = int(rest[:i], 16)
            except Exception:
                break
            if n == 0:
                break
            out += rest[i + 2:i + 2 + n]
            rest = rest[i + 2 + n + 2:]
        body = out
    if b"content-encoding: gzip" in hl:
        try:
            body = gzip.decompress(body)
        except Exception:
            pass
    status = head.split(b"\r\n")[0].decode("latin1", "ignore")
    if " 200 " not in status + " ":
        raise RuntimeError("HTTP %s" % status)
    return json.loads(body.decode("utf-8", "ignore"))


def api(net, path, tries=3):
    host = NETS[net]["host"]
    last = None
    for k in range(tries):
        for ip in ips_for(net)[:4]:
            try:
                return http_json(ip, host, path)
            except Exception as e:  # noqa: BLE001
                last = e
        time.sleep(1.0 + k)
    raise RuntimeError("接口取数失败：%s" % last)


# ---------- 采集 ----------

def dstr(days_ago):
    return (datetime.datetime.utcnow().date() - datetime.timedelta(days=days_ago)).isoformat()


def day_ops_totals(net="mainnet", days=1, max_pages=600):
    """用 /ledgers 的 operation_count 统计每天真实的操作总数（比逐笔翻页省 20 倍）。"""
    start_day = dstr(days - 1)
    per_day = {}
    cursor = None
    pages = 0
    while pages < max_pages:
        path = "/ledgers?order=desc&limit=200"
        if cursor:
            path += "&cursor=%s" % cursor
        d = api(net, path)
        recs = (d.get("_embedded") or {}).get("records") or []
        if not recs:
            break
        stop = False
        for r in recs:
            day = str(r.get("closed_at") or "")[:10]
            if not day:
                continue
            if day < start_day:
                stop = True
                continue
            n = r.get("operation_count")
            if n is None:
                n = (r.get("successful_transaction_count") or 0) + (r.get("failed_transaction_count") or 0)
            per_day[day] = per_day.get(day, 0) + int(n or 0)
        cursor = recs[-1].get("paging_token")
        pages += 1
        if stop or not cursor:
            break
        time.sleep(0.1)
    return per_day, pages


def collect(net="mainnet", days=7, max_pages=400, progress=None, use_factor=True):
    """向前翻页直到越过 days 天，按 UTC 日归集。"""
    start_day = dstr(days - 1)
    daily = {}
    cursor = None
    pages = 0
    total = 0
    tmin = tmax = None
    per_type = {}
    while pages < max_pages:
        path = "/operations?order=desc&limit=200&include_failed=false"
        if cursor:
            path += "&cursor=%s" % cursor
        d = api(net, path)
        recs = (d.get("_embedded") or {}).get("records") or []
        if not recs:
            break
        stop = False
        for r in recs:
            ts = str(r.get("created_at") or "")
            day = ts[:10]
            if not day:
                continue
            if day < start_day:
                stop = True
                continue
            typ = str(r.get("type") or "")
            try:
                amt = float(r.get("amount") or 0)
            except Exception:
                amt = 0.0
            cell = daily.setdefault(day, {"d": day, "cbb_n": 0, "cbb_v": 0.0,
                                          "pay_n": 0, "pay_v": 0.0,
                                          "claim_n": 0, "acc_n": 0, "_smp": 0})
            cell["_smp"] += 1
            if typ == "create_claimable_balance":
                cell["cbb_n"] += 1
                cell["cbb_v"] += amt
            elif typ == "payment":
                cell["pay_n"] += 1
                cell["pay_v"] += amt
            elif typ == "claim_claimable_balance":
                cell["claim_n"] += 1
            elif typ == "create_account":
                cell["acc_n"] += 1
            per_type[typ] = per_type.get(typ, 0) + 1
            total += 1
            if tmin is None or ts < tmin:
                tmin = ts
            if tmax is None or ts > tmax:
                tmax = ts
        cursor = recs[-1].get("paging_token")
        pages += 1
        if progress:
            try:
                progress(pages, total, min(daily) if daily else "")
            except Exception:
                pass
        if stop or not cursor:
            break
        time.sleep(0.12)
    latest_ledger = 0
    try:
        lg = api(net, "/ledgers?order=desc&limit=1")
        lrecs = (lg.get("_embedded") or {}).get("records") or []
        if lrecs:
            latest_ledger = int(lrecs[0].get("sequence") or 0)
    except Exception:
        pass
    factor = 1.0
    day_total = 0
    factor_by_day = {}
    if use_factor:
        try:
            totals, lp = day_ops_totals(net, days=max(1, days), max_pages=600)
            for dy, cell in daily.items():
                smp = cell.get("_smp") or 0
                tot = int(totals.get(dy) or 0)
                if smp and tot:
                    factor_by_day[dy] = round(tot / float(smp), 2)
            if daily:
                last_day = max(daily)
                day_total = int(totals.get(last_day) or 0)
                factor = factor_by_day.get(last_day, 1.0)
        except Exception:
            pass
    for cell in daily.values():
        cell.pop("_smp", None)
    return {
        "daily": [daily[k] for k in sorted(daily)],
        "pages": pages,
        "ops": total,
        "factor": factor,
        "factor_by_day": factor_by_day,
        "day_total": day_total,
        "per_type": per_type,
        "op_range": [tmin or "", tmax or ""],
        "latest_ledger": latest_ledger,
        "start_day": start_day,
    }


def merge_and_save(net, res):
    meta_path = data_path(net)
    old = {"meta": {}, "daily": []}
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                old = json.load(f)
        except Exception:
            pass
    cov_from = res["start_day"]
    keep = [r for r in (old.get("daily") or [])
            if str(r.get("d") or "")[:10] and str(r.get("d"))[:10] < cov_from]
    fbd = res.get("factor_by_day") or {}
    scaled = []
    for r in res["daily"]:
        f = float(fbd.get(r["d"], 1.0) or 1.0)
        g = dict(r)
        g["raw_n"] = int(r["pay_n"] + r["cbb_n"] + r["claim_n"] + r["acc_n"])
        g["factor"] = f
        if f != 1.0:
            for k in ("cbb_n", "pay_n", "claim_n", "acc_n"):
                g[k] = int(round(r[k] * f))
            for k in ("cbb_v", "pay_v"):
                g[k] = r[k] * f
        scaled.append(g)
    daily = keep + scaled
    daily.sort(key=lambda r: r["d"])
    for r in daily:
        r["cbb_v"] = round(float(r.get("cbb_v") or 0), 7)
        r["pay_v"] = round(float(r.get("pay_v") or 0), 7)
    out = {
        "meta": {
            "source": "%s 官方 Horizon 接口自动采集（%s，按账本 operation_count 折算）" % (
                NETS[net]["label"], NETS[net]["host"]),
            "network": net,
            "sampled": res["ops"],
            "factor": res.get("factor") or 1,
            "day_total": res.get("day_total") or 0,
            "latest_ledger": res["latest_ledger"],
            "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "op_range": res["op_range"],
            "pages": res["pages"],
            "auto": True,
        },
        "daily": daily,
    }
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return meta_path, out


def targets():
    out = []
    for d in _dirs():
        if d:
            out.append(d)
    return out


def _dirs():
    import sys
    ds = []
    try:
        mp = getattr(sys, "_MEIPASS", "")
        if mp:
            ds.append(mp)
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        ds.append(os.path.dirname(os.path.abspath(sys.executable)))
    ds.append(os.path.dirname(os.path.abspath(__file__)))
    # 部署目录：源码目录旁边常见的运行目录
    ds.append(r"C:\Pi节点守护神")
    return [d for d in dict.fromkeys(ds) if os.path.isdir(d)]


def data_path(net):
    for d in _dirs():
        p = os.path.join(d, NETS[net]["file"])
        if os.path.isfile(p):
            return p
    return os.path.join(_dirs()[0], NETS[net]["file"])


def run(net="mainnet", days=7, max_pages=400, progress=None, mirror=True, use_factor=True):
    res = collect(net, days, max_pages, progress, use_factor)
    path, out = merge_and_save(net, res)
    names = [NETS[net]["file"]]
    if NETS[net].get("alias"):
        names.append(NETS[net]["alias"])
    if mirror:
        for d in _dirs():
            for nm in names:
                t = os.path.join(d, nm)
                if os.path.abspath(t) != os.path.abspath(path):
                    try:
                        with open(t, "w", encoding="utf-8") as f:
                            json.dump(out, f, ensure_ascii=False, indent=1)
                    except Exception:
                        pass
    return res, path


def show():
    for net in ("mainnet", "testnet2"):
        p = data_path(net)
        print("=" * 60)
        print(net, p, "存在" if os.path.isfile(p) else "不存在")
        if not os.path.isfile(p):
            continue
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        m = d.get("meta") or {}
        print("  源:", m.get("source"), "| 采集", m.get("sampled"), "笔 | 最新账本", m.get("latest_ledger"))
        for r in (d.get("daily") or [])[-10:]:
            print("   %s 映射 %d/%.2fπ 支付 %d/%.2fπ 领取 %d 新账户 %d" % (
                r["d"], r["cbb_n"], r["cbb_v"], r["pay_n"], r["pay_v"], r["claim_n"], r["acc_n"]))


if __name__ == "__main__":
    import sys
    argv = sys.argv[1:]
    if "--show" in argv:
        show()
        sys.exit(0)
    net = "mainnet" if "mainnet" in argv else ("testnet2" if "testnet2" in argv else "mainnet")
    days = 7
    if "--days" in argv:
        days = int(argv[argv.index("--days") + 1])
    pages = 400
    if "--pages" in argv:
        pages = int(argv[argv.index("--pages") + 1])
    t0 = time.time()
    use_factor = "--no-factor" not in argv
    res, path = run(net, days, pages, use_factor=use_factor,
                    progress=lambda p, n, d: print(
                        "   第 %d 页，累计 %d 笔，已回到 %s" % (p, n, d)))
    print("\n完成 %.1fs -> %s" % (time.time() - t0, path))
    print("页数 %d | 操作 %d | 时间 %s ~ %s | 最新账本 %d" % (
        res["pages"], res["ops"], res["op_range"][0], res["op_range"][1], res["latest_ledger"]))
    for r in res["daily"]:
        print("  %s 映射 %d/%.4fπ 支付 %d/%.4fπ 领取 %d 新账户 %d" % (
            r["d"], r["cbb_n"], r["cbb_v"], r["pay_n"], r["pay_v"], r["claim_n"], r["acc_n"]))
