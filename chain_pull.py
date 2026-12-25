# -*- coding: utf-8 -*-
"""链上账本数据拉取器（Windows 端 / v131）

从 Cloudflare KV 取云主机每天采好的 chain_daily.json，校验后写入本机：
  - C:\\Pi节点守护神\\chain_daily.json（主文件）

v131 改动：不再"假成功"。只有云端确实比本机新（最后一天更晚）才覆盖并报 ✅；
云端与本地一样旧时明确报 ⚠ 上游断供第 N 天，退出码 1；云端比本地旧时不覆盖，退出码 0。
凭证不写在代码里：从 chain_pull.cfg 或环境变量 PI_CF_TOKEN / PI_CF_ACC / PI_CF_KV_NS 读取。
"""
import datetime as dt
import json
import os
import shutil
import urllib.request

CF_TOKEN = os.environ.get("PI_CF_TOKEN", "")
CF_ACC = os.environ.get("PI_CF_ACC", "")
CF_KV_NS = os.environ.get("PI_CF_KV_NS", "")
CF_KV_KEY = "chain_daily"

MASTER = r"C:\Pi节点守护神\chain_daily.json"
LOG_PATH = r"C:\Pi节点守护神\chain_pull.log"
_CFG = os.path.join(os.path.dirname(MASTER), "chain_pull.cfg")


def _load_cfg():
    global CF_TOKEN, CF_ACC, CF_KV_NS
    try:
        with open(_CFG, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip()
                if k == "token":
                    CF_TOKEN = CF_TOKEN or v
                elif k == "account":
                    CF_ACC = CF_ACC or v
                elif k == "namespace":
                    CF_KV_NS = CF_KV_NS or v
    except Exception:  # noqa: BLE001
        pass


def log(msg):
    line = "%s  %s" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass
    print(line, flush=True)


def fetch():
    if not (CF_TOKEN and CF_ACC and CF_KV_NS):
        raise RuntimeError("缺少 Cloudflare 凭证：请在 chain_pull.cfg 写 token/account/namespace")
    url = "https://api.cloudflare.com/client/v4/accounts/%s/storage/kv/namespaces/%s/values/%s" % (
        CF_ACC, CF_KV_NS, CF_KV_KEY)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + CF_TOKEN})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read()


def local_state():
    try:
        with open(MASTER, "r", encoding="utf-8") as f:
            d = json.load(f)
        rows = d.get("daily") or []
        meta = d.get("meta") or {}
        return (max(r["d"] for r in rows) if rows else ""), (meta.get("updated") or ""), len(rows)
    except Exception:  # noqa: BLE001
        return "", "", 0


def main():
    _load_cfg()
    try:
        raw = fetch()
    except Exception as e:  # noqa: BLE001
        log("❌ 拉取失败（云端读不到）：%s" % e)
        return 2

    try:
        doc = json.loads(raw.decode("utf-8"))
        rows = doc.get("daily") or []
        assert rows, "daily 为空"
    except Exception as e:  # noqa: BLE001
        log("❌ 云端数据不合法，放弃写入：%r" % e)
        return 3

    remote_last = max(r["d"] for r in rows)
    remote_upd = (doc.get("meta") or {}).get("updated") or "--"
    old_last, _old_upd, old_n = local_state()

    if old_last and remote_last < old_last:
        log("云端最新 %s 比本机 %s 旧，不覆盖" % (remote_last, old_last))
        return 0

    if old_last and remote_last == old_last:
        try:
            gap = max(0, (dt.datetime.now(dt.timezone.utc).date() - dt.date.fromisoformat(remote_last)).days - 1)
        except Exception:  # noqa: BLE001
            gap = -1
        if gap > 0:
            log("⚠ 无新数据：云端最新仍是 %s（meta.updated=%s，已 %d 天没采到新账本，上游 Pi API 断供）"
                % (remote_last, remote_upd, gap))
        else:
            log("· 无新数据：云端最新 %s，与本地一致（正常，昨天整天的数据要等今天采完）" % remote_last)
        return 1

    tmp = MASTER + ".tmp"
    with open(tmp, "wb") as f:
        f.write(raw)
    if os.path.isfile(MASTER):
        try:
            shutil.copy2(MASTER, MASTER + ".bak")
        except Exception:  # noqa: BLE001
            pass
    os.replace(tmp, MASTER)

    log("✅ 已更新：%d 天 → %d 天，%s ~ %s（meta.updated=%s）" % (
        old_n, len(rows), min(r["d"] for r in rows), remote_last, remote_upd))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
