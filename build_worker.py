# -*- coding: utf-8 -*-
"""
把 site/ 下的静态页打成一个 Cloudflare Worker 脚本（内嵌 HTML，部署只需一次 API 调用）。
用法：python build_worker.py
产物：worker.js
"""
import io
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "site")
OUT = os.path.join(HERE, "worker.js")
DOWNLOAD_URL = "https://aka.doubaocdn.com/s/J19oIAEFfV"
VERSION = "V1.66.97"
# Pi 开发者后台给的域名归属验证 key，从同目录文本文件读；没有就留空（路由返回 404）
PI_KEY_PATH = os.path.join(HERE, "pi_validation_key.txt")
try:
    PI_KEY = io.open(PI_KEY_PATH, encoding="utf-8").read().strip()
except Exception:  # noqa: BLE001
    PI_KEY = ""

PAGES = {
    "/": "site/index.html",
    "/index.html": "site/index.html",
    "/en": "site/en/index.html",
    "/en/": "site/en/index.html",
    "/privacy": "site/privacy.html",
    "/privacy/": "site/privacy.html",
    "/terms": "site/terms.html",
    "/terms/": "site/terms.html",
}

ROUTES = {}
for route, rel in PAGES.items():
    p = os.path.join(HERE, rel)
    html = io.open(p, encoding="utf-8").read()
    ROUTES[route] = html

NOT_FOUND = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>404 · AihuNode</title>
<style>body{margin:0;background:#0d0a18;color:#e6e0ff;font:15px/1.8 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center}
.box{text-align:center;padding:32px}.big{font-size:64px;color:#37e0a8;font-weight:800;line-height:1}
a{color:#cdb9ff;text-decoration:none}</style></head><body><div class="box">
<div class="big">404</div><p>这个页面不存在 · Page not found</p><p><a href="/">回首页 Home</a> · <a href="/privacy/">隐私 Privacy</a> · <a href="/terms/">条款 Terms</a></p>
</div></body></html>"""

JS = """// AihuNode 站点 Worker（由 build_worker.py 生成，勿手改）
const VERSION = __VERSION__;
const DOWNLOAD_URL = __DOWNLOAD__;
const PI_KEY = __PIKEY__;
const PAGES = __PAGES__;
const NOT_FOUND = __NOTFOUND__;

const HTTP_HEADERS = {
  "content-type": "text/html; charset=utf-8",
  "cache-control": "public, max-age=300",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
  "x-frame-options": "SAMEORIGIN",
  "permissions-policy": "geolocation=(), microphone=(), camera=()",
};

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\\/+$/, "") || "/";
    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response("405 read-only site", { status: 405 });
    }
    if (path === "/health") {
      return new Response(JSON.stringify({ ok: true, version: VERSION }), {
        headers: { "content-type": "application/json" },
      });
    }
    if (path === "/download" || path === "/dl") {
      return new Response(null, {
        status: 302,
        headers: { location: DOWNLOAD_URL, "cache-control": "no-store" },
      });
    }
    // Pi 域名归属验证：https://aihunode.com/validation-key.txt 必须原样返回 key
    if (path === "/validation-key.txt" || path === "/.well-known/validation-key.txt") {
      return new Response(PI_KEY, {
        status: PI_KEY ? 200 : 404,
        headers: {
          "content-type": "text/plain; charset=utf-8",
          "cache-control": "no-store",
          "x-content-type-options": "nosniff",
        },
      });
    }
    const page = PAGES[path];
    if (page) {
      return new Response(page, { headers: HTTP_HEADERS });
    }
    return new Response(NOT_FOUND, { status: 404, headers: HTTP_HEADERS });
  },
};
"""

js = (JS
      .replace("__VERSION__", json.dumps(VERSION, ensure_ascii=False))
      .replace("__DOWNLOAD__", json.dumps(DOWNLOAD_URL))
      .replace("__PIKEY__", json.dumps(PI_KEY))
      .replace("__PAGES__", json.dumps(ROUTES, ensure_ascii=False))
      .replace("__NOTFOUND__", json.dumps(NOT_FOUND, ensure_ascii=False)))

io.open(OUT, "w", encoding="utf-8", newline="\n").write(js)
print("worker.js 已生成：%d 字节，路由 %d 个" % (len(js.encode("utf-8")), len(ROUTES)))
for r in sorted(ROUTES):
    print("  ", r, len(ROUTES[r].encode("utf-8")), "字节")
