# -*- coding: utf-8 -*-
"""
把手机版（site/app 下的静态页）部署成独立 Worker：aihunode-app，挂到 app.aihunode.com
凭据只从环境变量读，不写盘：
    $env:CLOUDFLARE_API_TOKEN = "cfut_..."
用法：
    py -3.12 deploy_app.py --dry   # 只验证令牌 + 打包体积，不上传
    py -3.12 deploy_app.py         # 打包 → 上传 → 绑定自定义域（失败退路由）
"""
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

API = "https://api.cloudflare.com/client/v4"
SCRIPT_NAME = "aihunode-app"
ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "fd26a9bd865afe4420d0c55f6b3b07cd")
ZONE_ID = os.environ.get("CF_ZONE_ID", "367303469ae27d994825afbd666b5ad5")
HOST = "app.aihunode.com"
ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "site", "app")

CT = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
      ".js": "application/javascript; charset=utf-8", ".png": "image/png",
      ".jpg": "image/jpeg", ".svg": "image/svg+xml", ".ico": "image/x-icon",
      ".json": "application/json; charset=utf-8", ".webp": "image/webp"}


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
            print("  [跳过] %s %s -> HTTP %s %s" % (method, path, e.code, txt[:220]))
            return {"success": False, "raw": txt}
        raise SystemExit("HTTP %s %s -> %s" % (e.code, path, txt[:400]))


def build():
    """把 site/app 的所有文件包进一个 Worker 脚本（无外部依赖，单脚本可部署）"""
    files = {}
    for name in sorted(os.listdir(SRC)):
        p = os.path.join(SRC, name)
        if not os.path.isfile(p):
            continue
        ext = os.path.splitext(name)[1].lower()
        raw = open(p, "rb").read()
        try:
            text = raw.decode("utf-8")
            files["/" + name] = {"t": CT.get(ext, "application/octet-stream"), "s": text}
        except UnicodeDecodeError:
            import base64
            files["/" + name] = {"t": CT.get(ext, "application/octet-stream"),
                                 "b": base64.b64encode(raw).decode("ascii")}

    js = """const VERSION = "V1.66.78";
const FILES = %s;
function pick(path) {
  let p = path.replace(/\\/+$/, "");
  if (p === "" || p === "/") p = "/index.html";
  if (FILES[p]) return p;
  if (FILES[p + ".html"]) return p + ".html";
  if (FILES[p + "/index.html"]) return p + "/index.html";
  return null;
}
export default {
  async fetch(req) {
    const url = new URL(req.url);
    if (url.pathname === "/health") {
      return new Response(JSON.stringify({ ok: true, version: VERSION, files: Object.keys(FILES).length }),
        { headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
    }
    if (req.method !== "GET" && req.method !== "HEAD") {
      return new Response("method not allowed", { status: 405 });
    }
    const hit = pick(url.pathname);
    if (!hit) {
      return new Response("404", { status: 404, headers: { "content-type": "text/plain; charset=utf-8" } });
    }
    const f = FILES[hit];
    const cache = hit === "/index.html" ? "public, max-age=120" : "public, max-age=600";
    if (f.b) {
      return new Response(Uint8Array.from(atob(f.b), c => c.charCodeAt(0)),
        { headers: { "content-type": f.t, "cache-control": cache } });
    }
    return new Response(f.s, { headers: { "content-type": f.t, "cache-control": cache } });
  }
};
""" % json.dumps(files, ensure_ascii=False)
    return js.encode("utf-8"), len(files)


def upload(js):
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
    return bool(r.get("success"))


def domain():
    cur = call("GET", "/accounts/%s/workers/domains" % ACCOUNT_ID, soft=True).get("result") or []
    hit = [d for d in cur if d.get("hostname") == HOST]
    if hit:
        print("已有自定义域:", hit[0].get("hostname"), "->", hit[0].get("service"))
        return True
    r = call("PUT", "/accounts/%s/workers/domains" % ACCOUNT_ID,
             {"zone_id": ZONE_ID, "hostname": HOST,
              "service": SCRIPT_NAME, "environment": "production"}, soft=True)
    print("自定义域绑定:", r.get("success"), (r.get("raw", "")[:220] if not r.get("success") else ""))
    return bool(r.get("success"))


def dns_and_route():
    """兜底：先建一条占位 DNS（100:: 代理），再挂路由"""
    d = call("POST", "/zones/%s/dns_records" % ZONE_ID,
             {"type": "AAAA", "name": HOST, "content": "100::", "proxied": True,
              "ttl": 1, "comment": "aihunode-app worker"}, soft=True)
    print("DNS 记录:", d.get("success"), (d.get("raw", "")[:220] if not d.get("success") else ""))
    r = call("POST", "/zones/%s/workers/routes" % ZONE_ID,
             {"pattern": HOST + "/*", "script": SCRIPT_NAME}, soft=True)
    print("路由绑定:", r.get("success"), (r.get("raw", "")[:220] if not r.get("success") else ""))
    return bool(r.get("success"))


def verify_token():
    v = call("GET", "/accounts/%s/tokens/verify" % ACCOUNT_ID, soft=True)
    if v.get("success"):
        return v.get("result") or {}
    v2 = call("GET", "/user/tokens/verify", soft=True)
    return (v2.get("result") or {}) if v2.get("success") else {}


def main():
    dry = "--dry" in sys.argv
    r = verify_token()
    print("令牌:", r.get("status"), "到期:", r.get("expires_on"))
    js, n = build()
    print("打包: %d 个文件，脚本 %.1f KB" % (n, len(js) / 1024.0))
    if dry:
        print("dry run 结束，未上传")
        return
    if not upload(js):
        raise SystemExit("脚本上传失败")
    ok = domain()
    if not ok:
        ok = dns_and_route()
    print("结果:", "已绑定 " + HOST if ok else "未绑定，需要区域级权限")
    print("验证: https://%s/" % HOST)


if __name__ == "__main__":
    main()
