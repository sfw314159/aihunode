# -*- coding: utf-8 -*-
"""
把 worker.js 部署到 Cloudflare（aihunode.com 站点）—— 账户级 API 令牌版本。
凭据只从环境变量读，不写盘：
    $env:CLOUDFLARE_API_TOKEN = "cfat_..."   # 账户 API 令牌（Workers Scripts Write）
用法：
    python deploy_site.py --dry     # 只验证 token、查 zone，不上传
    python deploy_site.py           # 上传脚本 + 挂域名（先试自定义域，再退路由）
"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

API = "https://api.cloudflare.com/client/v4"
SCRIPT_NAME = "aihunode-site"
ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "fd26a9bd865afe4420d0c55f6b3b07cd")
ZONE_ID = os.environ.get("CF_ZONE_ID", "367303469ae27d994825afbd666b5ad5")
HOST = "aihunode.com"
WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "worker.js")


def tok():
    t = (os.environ.get("CLOUDFLARE_API_TOKEN") or "").strip()
    if not t:
        raise SystemExit("缺少 CLOUDFLARE_API_TOKEN 环境变量")
    return t


def call(method, path, body=None, ctype="application/json", soft=False):
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + tok())
    req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        if soft:
            print("  [跳过] %s %s -> HTTP %s %s" % (method, path, e.code, txt[:200]))
            return {"success": False, "raw": txt}
        raise SystemExit("HTTP %s %s -> %s" % (e.code, path, txt[:400]))


def upload():
    js = open(WORKER, "rb").read()
    b = "----aihunode" + uuid.uuid4().hex
    meta = json.dumps({"main_module": "worker.js", "compatibility_date": "2024-11-01",
                       "observability": {"enabled": True}})
    body = ("--%s\r\nContent-Disposition: form-data; name=\"metadata\"\r\n"
            "Content-Type: application/json\r\n\r\n%s\r\n" % (b, meta)).encode()
    body += ("--%s\r\nContent-Disposition: form-data; name=\"worker.js\"; filename=\"worker.js\"\r\n"
             "Content-Type: application/javascript+module\r\n\r\n" % b).encode()
    body += js + ("\r\n--%s--\r\n" % b).encode()
    r = call("PUT", "/accounts/%s/workers/scripts/%s" % (ACCOUNT_ID, SCRIPT_NAME), body,
             ctype="multipart/form-data; boundary=" + b)
    print("上传脚本: success=%s 大小=%d 字节" % (r.get("success"), len(js)))
    return r.get("success")


def domain():
    cur = call("GET", "/accounts/%s/workers/domains" % ACCOUNT_ID, soft=True).get("result") or []
    hit = [d for d in cur if d.get("hostname") == HOST]
    if hit:
        print("已有自定义域:", hit[0].get("hostname"), "->", hit[0].get("service"))
        return True
    r = call("PUT", "/accounts/%s/workers/domains" % ACCOUNT_ID,
             {"zone_id": ZONE_ID, "hostname": HOST,
              "service": SCRIPT_NAME, "environment": "production"}, soft=True)
    print("自定义域绑定:", r.get("success"), (r.get("raw", "")[:200] if not r.get("success") else ""))
    return bool(r.get("success"))


def route():
    r = call("POST", "/zones/%s/workers/routes" % ZONE_ID,
             {"pattern": HOST + "/*", "script": SCRIPT_NAME}, soft=True)
    print("路由绑定:", r.get("success"), (r.get("raw", "")[:200] if not r.get("success") else ""))
    return bool(r.get("success"))


def verify():
    """令牌校验：账户级令牌走 /accounts/{id}/tokens/verify；
    用户级令牌（cfut_ 前缀）只有 /user/tokens/verify 认，要退一下。"""
    v = call("GET", "/accounts/%s/tokens/verify" % ACCOUNT_ID, soft=True)
    if v.get("success"):
        return v.get("result") or {}
    v2 = call("GET", "/user/tokens/verify", soft=True)
    return (v2.get("result") or {}) if v2.get("success") else {}


def main():
    dry = "--dry" in sys.argv
    r = verify()
    print("令牌:", r.get("status"), "到期:", r.get("expires_on"))
    if not r.get("status"):
        raise SystemExit("令牌无效或权限不足")
    z = call("GET", "/zones/" + ZONE_ID, soft=True).get("result") or {}
    print("域名:", z.get("name"), z.get("status"))
    if dry:
        print("dry run 结束，未上传")
        return
    if not upload():
        raise SystemExit("脚本上传失败")
    ok = domain()
    if not ok:
        ok = route()
    print("结果:", "已绑定自定义域" if ok else "未绑定，需要区域级权限")
    print("验证: https://%s/health" % HOST)


if __name__ == "__main__":
    main()
