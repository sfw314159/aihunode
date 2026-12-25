# -*- coding: utf-8 -*-
"""
官方区块浏览器导出 -> chain_daily.json 导入器（纯标准库，可被 PyInstaller 打包）

用法：
    python ledger_import.py D:\\sc\\test2.xlsx --tag mainnet
    python ledger_import.py D:\\sc\\a.xlsx D:\\sc\\b.xlsx --tag testnet2
    python ledger_import.py --show            # 只看当前 chain_daily.json 概览

字段：id / transaction_successful / source_account / type / type_i
      / created_at / transaction_hash / asset_type / from / to / amount
按 created_at 的 UTC 日期归集：
    create_claimable_balance -> cbb_n / cbb_v
    payment                  -> pay_n / pay_v
    claim_claimable_balance  -> claim_n
    create_account           -> acc_n
"""
import os
import re
import sys
import json
import time
import zipfile
import datetime
import xml.etree.ElementTree as ET

DATA_NAME = "chain_daily.json"
SEEN_NAME = "chain_ops_seen.txt"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _dirs():
    out = []
    try:
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            out.append(meipass)
    except Exception:
        pass
    exe = sys.executable if getattr(sys, "frozen", False) else ""
    if exe:
        out.append(os.path.dirname(os.path.abspath(exe)))
    out.append(os.path.dirname(os.path.abspath(__file__)))
    return [d for d in dict.fromkeys(out) if d]


def _main_dir():
    """优先写 exe 同目录（绿色版：程序在哪，数据在哪）。"""
    for d in _dirs():
        try:
            if os.access(d, os.W_OK):
                return d
        except Exception:
            continue
    return _dirs()[0]


def _col_idx(ref):
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_xlsx(path):
    """读第一张工作表，返回 [dict, ...]（键为表头）。"""
    z = zipfile.ZipFile(path)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall(NS + "si"):
            shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
    sheets = sorted(n for n in z.namelist()
                    if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    if not sheets:
        raise RuntimeError("xlsx 里没有工作表：" + path)
    root = ET.fromstring(z.read(sheets[0]))
    table = []
    for r in root.iter(NS + "row"):
        cells = {}
        for c in r.findall(NS + "c"):
            ref = c.get("r") or ""
            t = c.get("t")
            v = c.find(NS + "v")
            isel = c.find(NS + "is")
            val = None
            if t == "s" and v is not None:
                try:
                    val = shared[int(v.text)]
                except Exception:
                    val = None
            elif isel is not None:
                val = "".join(x.text or "" for x in isel.iter(NS + "t"))
            elif v is not None:
                val = v.text
            if val is not None:
                cells[_col_idx(ref)] = val
        if cells:
            table.append([cells.get(i) for i in range(max(cells) + 1)])
    if not table:
        return []
    hdr = [str(h or "").strip() for h in table[0]]
    idx = {h: i for i, h in enumerate(hdr) if h}
    out = []
    for row in table[1:]:
        d = {}
        for k, i in idx.items():
            d[k] = row[i] if i < len(row) else None
        out.append(d)
    return out


def _fnum(x):
    try:
        return float(x)
    except Exception:
        return 0.0


def load_seen():
    p = os.path.join(_main_dir(), SEEN_NAME)
    s = set()
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        s.add(line)
        except Exception:
            pass
    return s, p


def load_daily():
    p = os.path.join(_main_dir(), DATA_NAME)
    if not os.path.isfile(p):
        return {"meta": {}, "daily": []}
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return {"meta": {}, "daily": []}
    return {"meta": raw.get("meta") or {}, "daily": raw.get("daily") or []}


def import_files(paths, tag="mainnet"):
    seen, seen_path = load_seen()
    cur = load_daily()
    day = {}
    for r in cur["daily"]:
        d = str(r.get("d") or "")[:10]
        if not d:
            continue
        day[d] = {
            "d": d,
            "cbb_n": int(_fnum(r.get("cbb_n"))), "cbb_v": _fnum(r.get("cbb_v")),
            "pay_n": int(_fnum(r.get("pay_n"))), "pay_v": _fnum(r.get("pay_v")),
            "claim_n": int(_fnum(r.get("claim_n"))), "acc_n": int(_fnum(r.get("acc_n"))),
        }

    added = skipped = 0
    tmin = tmax = None
    new_seen = []
    per_type = {}
    for path in paths:
        rows = read_xlsx(path)
        for r in rows:
            opid = str(r.get("id") or "").strip()
            if not opid:
                continue
            if opid in seen:
                skipped += 1
                continue
            seen.add(opid)
            new_seen.append(opid)
            ts = str(r.get("created_at") or "")
            d = ts[:10]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                continue
            typ = str(r.get("type") or "")
            amt = _fnum(r.get("amount"))
            cell = day.setdefault(d, {"d": d, "cbb_n": 0, "cbb_v": 0.0,
                                      "pay_n": 0, "pay_v": 0.0,
                                      "claim_n": 0, "acc_n": 0})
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
            added += 1
            if tmin is None or ts < tmin:
                tmin = ts
            if tmax is None or ts > tmax:
                tmax = ts

    daily = [day[k] for k in sorted(day)]
    for r in daily:
        r["cbb_v"] = round(r["cbb_v"], 7)
        r["pay_v"] = round(r["pay_v"], 7)

    meta = cur["meta"] or {}
    meta.update({
        "source": "%s 官方区块浏览器导出（blockexplorer.minepi.com）" % (
            "主网" if tag == "mainnet" else "测试网 testnet2"),
        "network": tag,
        "sampled": int(_fnum(meta.get("sampled"))) + added,
        "factor": 1,
        "latest_ledger": meta.get("latest_ledger") or 0,
        "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "op_range": [tmin or "", tmax or ""],
    })

    out = {"meta": meta, "daily": daily}
    dpath = os.path.join(_main_dir(), DATA_NAME)
    with open(dpath, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    if new_seen:
        with open(seen_path, "a", encoding="utf-8") as f:
            f.write("\n".join(new_seen) + "\n")

    return {
        "file": dpath,
        "added": added,
        "skipped": skipped,
        "days": len(daily),
        "first": daily[0]["d"] if daily else "",
        "last": daily[-1]["d"] if daily else "",
        "op_range": [tmin or "", tmax or ""],
        "per_type": per_type,
        "daily": daily,
    }


def show():
    cur = load_daily()
    p = os.path.join(_main_dir(), DATA_NAME)
    print("文件:", p, "存在" if os.path.isfile(p) else "不存在")
    meta = cur["meta"] or {}
    for k in ("source", "network", "sampled", "factor", "latest_ledger", "updated", "op_range"):
        if k in meta:
            print("  %-14s %s" % (k, meta[k]))
    print("  天数 %d" % len(cur["daily"]))
    for r in cur["daily"][-30:]:
        print("   %s 映射 %d笔/%.2fπ  支付 %d笔/%.2fπ  领取 %d  新账户 %d" % (
            r["d"], r["cbb_n"], r["cbb_v"], r["pay_n"], r["pay_v"], r["claim_n"], r["acc_n"]))


def main(argv):
    if "--show" in argv:
        show()
        return 0
    tag = "mainnet"
    if "--tag" in argv:
        i = argv.index("--tag")
        if i + 1 < len(argv):
            tag = argv[i + 1]
            argv = argv[:i] + argv[i + 2:]
    paths = [a for a in argv[1:] if a.lower().endswith((".xlsx", ".xlsm"))]
    if not paths:
        print("用法: ledger_import.py <文件.xlsx> [更多.xlsx] [--tag mainnet|testnet2] | --show")
        return 1
    res = import_files(paths, tag)
    print(json.dumps({k: v for k, v in res.items() if k != "daily"},
                     ensure_ascii=False, indent=1))
    print("按天:")
    for r in res["daily"]:
        print("  %s  映射 %d笔 / %.4f π   支付 %d笔 / %.4f π   领取 %d   新账户 %d" % (
            r["d"], r["cbb_n"], r["cbb_v"], r["pay_n"], r["pay_v"], r["claim_n"], r["acc_n"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
