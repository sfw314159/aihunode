# -*- coding: utf-8 -*-
"""
链上账本每日采集器  (PiNodeGuardian / chain.py 配套)

口径与面板一致：
  - 每天约 8640 个账本（10 秒一个），每天均匀抽 PER_DAY 个账本取样，按 8640/PER_DAY 折算全天
  - UTC 日切
  - 映射 = create_claimable_balance（下发可领余额）
  - 支付 = payment（含 path_payment）
  - 领取 = claim_claimable_balance
  - 新账户 = create_account

用法：
  python chain_collect.py                # 补齐所有缺失日期（到昨天 UTC）
  python chain_collect.py --days 3       # 只补最近 3 天
  python chain_collect.py --verify 2026-11-30   # 只重算某天并与现有记录对比，不写文件
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.request

HORIZON = "https://api.mainnet.minepi.com"
MASTER = r"C:\Pi节点守护神\chain_daily.json"
LOG_PATH = r"C:\Pi节点守护神\chain_collect.log"
LOCK_PATH = r"C:\Pi节点守护神\chain_collect.lock"

# 需要同步的其他副本（应用运行时读它自己目录里的那份）
TARGETS = [
    MASTER,
    r"C:\Pi节点守护神\dist\PiNodeGuardian\_internal\chain_daily.json",
    r"C:\Pi节点守护神\安装包_v122\PiNodeGuardian\_internal\chain_daily.json",
]

PER_DAY = 2
LEDGERS_PER_DAY = 8640
FACTOR = LEDGERS_PER_DAY / float(PER_DAY)
UA = "PiNodeGuardian/1.0 (+chain-collect)"


def log(msg):
    line = "%s  %s" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    try:
        print(line, flush=True)
    except Exception:
        pass


class UpstreamDown(Exception):
    pass


def api(path, retries=3, timeout=30):
    """GET HORIZON + path，返回 JSON。网络/上游异常抛 UpstreamDown。"""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(HORIZON + path, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "ignore"))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 + 3 * i)
    raise UpstreamDown("%s -> %s" % (path, last))


def parse_ts(s):
    s = s.replace("Z", "+00:00")
    return dt.datetime.fromisoformat(s).astimezone(dt.timezone.utc).replace(tzinfo=None)


def latest_ledger():
    d = api("/ledgers?order=desc&limit=1")
    rec = d["_embedded"]["records"][0]
    return int(rec["sequence"]), parse_ts(rec["closed_at"])


def ledger_info(seq):
    d = api("/ledgers/%d" % seq)
    return int(d["sequence"]), parse_ts(d["closed_at"])


def ledger_at_ts(ts, ref_seq, ref_time):
    """估算 UTC 时间戳 ts 附近的账本号，再用 closed_at 迭代校正。"""
    seq = ref_seq - int(round((ref_time - ts).total_seconds() / 10.0))
    seq = max(2, seq)
    for _ in range(8):
        real_seq, real_t = ledger_info(seq)
        diff = (real_t - ts).total_seconds()
        if abs(diff) <= 10:
            return real_seq
        step = int(round(diff / 10.0))
        if step == 0:
            step = 1 if diff > 0 else -1
        seq = max(2, real_seq - step)
    return seq


def ledger_ops(seq):
    """取一个账本的全部操作。"""
    out = []
    url = "/ledgers/%d/operations?limit=200&order=asc" % seq
    pages = 0
    while url and pages < 40:
        d = api(url)
        out.extend(d.get("_embedded", {}).get("records") or [])
        url = ((d.get("_links") or {}).get("next") or {}).get("href") or ""
        if url.startswith(HORIZON):
            url = url[len(HORIZON):]
        pages += 1
    return out


def tally(ops):
    cbb_n = cbb_v = pay_n = pay_v = claim_n = acc_n = 0
    for o in ops:
        t = o.get("type")
        try:
            if t == "create_claimable_balance":
                cbb_n += 1
                cbb_v += float(o.get("amount") or 0)
            elif t == "payment":
                pay_n += 1
                pay_v += float(o.get("amount") or 0)
            elif t in ("path_payment_strict_send", "path_payment_strict_receive"):
                pay_n += 1
                pay_v += float(o.get("amount") or 0)
            elif t == "claim_claimable_balance":
                claim_n += 1
            elif t == "create_account":
                acc_n += 1
        except (TypeError, ValueError):
            continue
    # 原始计数，折算放到 day_row 里统一做
    return {
        "cbb_n": cbb_n, "cbb_v": cbb_v,
        "pay_n": pay_n, "pay_v": pay_v,
        "claim_n": claim_n, "acc_n": acc_n,
    }


def day_row(day, ref_seq, ref_time):
    """采某一天（UTC）：在 25% 和 75% 两个点位各抽一个账本。"""
    base = dt.datetime(day.year, day.month, day.day)
    tot = {"cbb_n": 0, "cbb_v": 0.0, "pay_n": 0, "pay_v": 0.0, "claim_n": 0, "acc_n": 0}
    used = []
    for frac in (0.25, 0.75):
        ts = base + dt.timedelta(days=frac)
        seq = ledger_at_ts(ts, ref_seq, ref_time)
        # 抽样点跨到别的天就跳过
        real_seq, real_t = ledger_info(seq)
        if real_t.date() != day:
            log("  %s 抽样账本 %d 落在 %s，跳过" % (day, real_seq, real_t.date()))
            continue
        ops = ledger_ops(real_seq)
        one = tally(ops)
        for k in tot:
            tot[k] += one[k]
        used.append(real_seq)
        log("  %s 账本 %d 操作 %d 条" % (day, real_seq, len(ops)))
    if not used:
        return None
    scale = LEDGERS_PER_DAY / float(len(used))   # 抽样账本 -> 全天
    row = {"d": day.strftime("%Y-%m-%d")}
    row["cbb_n"] = int(round(tot["cbb_n"] * scale))
    row["cbb_v"] = round(tot["cbb_v"] * scale, 2)
    row["pay_n"] = int(round(tot["pay_n"] * scale))
    row["pay_v"] = round(tot["pay_v"] * scale, 2)
    row["claim_n"] = int(round(tot["claim_n"] * scale))
    row["acc_n"] = int(round(tot["acc_n"] * scale))
    return row


def load_doc():
    with open(MASTER, "r", encoding="utf-8") as f:
        return json.load(f)


def save_doc(doc):
    tmp = MASTER + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    # 备份一份
    try:
        if os.path.isfile(MASTER):
            with open(MASTER, "rb") as s, open(MASTER + ".bak", "wb") as d:
                d.write(s.read())
    except Exception:
        pass
    os.replace(tmp, MASTER)
    for p in TARGETS[1:]:
        try:
            if os.path.isfile(p):
                with open(MASTER, "rb") as s, open(p, "wb") as d:
                    d.write(s.read())
        except Exception as e:  # noqa: BLE001
            log("  同步 %s 失败：%s" % (p, e))


def acquire_lock():
    if os.path.isfile(LOCK_PATH):
        try:
            age = time.time() - os.path.getmtime(LOCK_PATH)
            if age < 3600:
                return False
        except Exception:
            pass
    with open(LOCK_PATH, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    return True


def release_lock():
    try:
        os.remove(LOCK_PATH)
    except Exception:
        pass


def main(argv):
    verify = None
    days_limit = 0
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--verify" and i + 1 < len(argv):
            verify = argv[i + 1]
            i += 2
            continue
        if a == "--days" and i + 1 < len(argv):
            days_limit = int(argv[i + 1])
            i += 2
            continue
        i += 1

    doc = load_doc()
    daily = doc.get("daily") or []
    daily.sort(key=lambda r: r.get("d") or "")
    have = {r.get("d") for r in daily}

    if verify:
        day = dt.date.fromisoformat(verify)
        ref_seq, ref_time = latest_ledger()
        log("校验模式：%s（最新账本 %d @ %s）" % (day, ref_seq, ref_time))
        row = day_row(day, ref_seq, ref_time)
        old = next((r for r in daily if r.get("d") == verify), None)
        log("新算: %s" % json.dumps(row, ensure_ascii=False))
        log("原值: %s" % json.dumps(old, ensure_ascii=False))
        return 0

    if not acquire_lock():
        log("已有采集进程在跑，退出")
        return 0

    try:
        ref_seq, ref_time = latest_ledger()
        log("最新账本 %d @ %s UTC" % (ref_seq, ref_time))
        today_utc = dt.datetime.utcnow().date()
        last_day = max(dt.date.fromisoformat(d) for d in have) if have else today_utc - dt.timedelta(days=1)
        start = last_day + dt.timedelta(days=1)
        end = today_utc - dt.timedelta(days=1)  # 只采已过完的 UTC 日
        if days_limit:
            start = max(start, end - dt.timedelta(days=days_limit - 1))
        if start > end:
            log("没有需要补的日期（已有到 %s）" % last_day)
            return 0

        log("需要补 %s ~ %s" % (start, end))
        added = []
        d = start
        while d <= end:
            row = day_row(d, ref_seq, ref_time)
            if row:
                daily = [r for r in daily if r.get("d") != row["d"]]
                daily.append(row)
                added.append(row["d"])
                log("  ✅ %s %s" % (row["d"], json.dumps(row, ensure_ascii=False)))
            d += dt.timedelta(days=1)

        if not added:
            log("本次没有采到新日期")
            return 3

        daily.sort(key=lambda r: r.get("d") or "")
        meta = doc.get("meta") or {}
        meta["updated"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        meta["window"] = "%s ~ %s" % (daily[0]["d"], daily[-1]["d"])
        meta["per_day"] = PER_DAY
        meta["factor"] = int(FACTOR)
        meta["latest_ledger"] = ref_seq
        doc["meta"] = meta
        doc["daily"] = daily
        save_doc(doc)
        log("写入完成，共 %d 天，新增 %d 天：%s" % (len(daily), len(added), ", ".join(added)))
        return 0
    except UpstreamDown as e:
        log("❌ 上游接口不可用，本次跳过：%s" % e)
        return 2
    except Exception as e:  # noqa: BLE001
        log("❌ 异常：%r" % e)
        return 1
    finally:
        release_lock()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
