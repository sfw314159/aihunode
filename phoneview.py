# -*- coding: utf-8 -*-
"""V1.66.45 —— 手机看板（只读）

设计原则（用户定调）：
  桌面端 = 唯一节点运行方；手机端 = 只读看板，只看不动。

因此这里只做三件事：
  1) 起一个本机 HTTP 服务（默认只绑局域网，端口 8787 起顺延）；
  2) 提供一个手机可读的单页，5 秒自动刷新；
  3) 所有请求必须带访问码（k=），没有写操作、没有端口/隧道/容器指令。

安全边界：GET only、无表单、无命令通道；访问码每次启动随机生成，写在设置里。
"""
import http.server
import json
import os
import random
import socket
import socketserver
import threading
import time
import urllib.parse
import urllib.request

_NOCODE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AihuNode · 需要访问码</title>
<style>
body{margin:0;background:#06251c url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='120' height='120'><text x='10' y='82' font-size='64' fill='%233ce69b' fill-opacity='0.08'>π</text></svg>") repeat;
color:#d8f5e8;font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.w{max-width:420px;margin:0 auto;padding:56px 22px}
h1{color:#3ce69b;font-size:20px;margin:0 0 4px}
.p{color:#9fd8c1;font-size:13px}
.card{margin-top:22px;background:#0b3a2b;border:1px solid #1c5f47;border-radius:12px;padding:18px}
.tt{font-size:16px;font-weight:700;color:#eafff6}
ol{padding-left:18px;margin:10px 0 0}
li{margin:8px 0;font-size:13.5px;color:#bfe9d8}
li span{color:#8fc7b2;font-size:12.5px}
input{width:100%;box-sizing:border-box;padding:12px;margin-top:12px;border-radius:8px;border:1px solid #2b7a5c;
background:#06251c;color:#d8f5e8;font-size:16px;letter-spacing:1px}
button{margin-top:12px;width:100%;padding:13px;border:0;border-radius:8px;background:#3ce69b;
color:#052a1e;font-weight:800;font-size:16px}
.ft{margin-top:18px;color:#6fa48f;font-size:12px;text-align:center}
</style></head><body><div class="w">
<h1>AihuNode · 爱护节点</h1>
<div class="p">手机看板 Phone board · 只读 read-only</div>
<div class="card">
<div class="tt">需要访问码 · Access code required</div>
<ol>
<li>回到电脑，点「手机看板」，扫弹窗里的二维码——那条链接自带访问码。<br>
<span>On the PC, open Phone view and scan the QR code; the link already carries the code.</span></li>
<li>或把电脑上显示的访问码填在下面：<br>
<span>Or type the access code shown on the PC:</span></li>
</ol>
<input id="c" placeholder="访问码 / Access code" autocomplete="off" autocapitalize="characters">
<button onclick="go()">进入 Enter</button>
</div>
<div class="ft">本工具为第三方独立开发，非 Pi 官方产品</div>
</div>
<script>
function go(){var i=document.getElementById('c');var v=(i.value||'').replace(/\s/g,'').toUpperCase();
if(!v){i.focus();return;}location.href='/?k='+encodeURIComponent(v);}
document.getElementById('c').addEventListener('keydown',function(e){if(e.key==='Enter'){go();}});
</script></body></html>"""

_PAGE = """<!DOCTYPE html>
<html lang="zh"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<title>AihuNode · 手机看板</title>
<style>
:root{--card:#0d2018;--line:rgba(64,222,152,.15);--line2:rgba(64,222,152,.34);
--text:#e9fff6;--dim:#8fb3a5;--dim2:#6b8b7e;--green:#3ce69b;--yellow:#e8b34a;--red:#ff5a5a;--r:16px;
--accent:#3ce69b;--glow:rgba(46,214,143,.16)}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html{-webkit-text-size-adjust:100%;overflow-x:hidden}
body{margin:0;max-width:100%;overflow-x:hidden;padding:14px 13px 28px;color:var(--text);font-variant-numeric:tabular-nums;
background:radial-gradient(900px 420px at 50% -12%,var(--glow),transparent 62%),
radial-gradient(720px 380px at 108% 6%,rgba(24,130,96,.13),transparent 60%),
linear-gradient(180deg,#071611 0%,#05100c 62%,#050f0b 100%);
background-attachment:fixed;
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif}
/* 水印：AihuNode 的 π 符号 + 品牌字，随五行相生主色走 */
body:before{content:"π";position:fixed;left:50%;top:34%;transform:translate(-50%,-50%);z-index:0;
font-size:78vmin;line-height:1;font-weight:700;color:var(--accent);opacity:.09;pointer-events:none;user-select:none}
body:after{content:"AihuNode · 爱护节点";position:fixed;left:50%;bottom:9%;transform:translateX(-50%);
z-index:0;font-size:10px;letter-spacing:.42em;color:var(--accent);opacity:.07;pointer-events:none;white-space:nowrap}
body>*{position:relative;z-index:1}
.hd{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:4px 0 13px;min-width:0}
.brand{display:flex;align-items:center;gap:10px;min-width:0;flex:1;font-size:20px;font-weight:800;letter-spacing:.2px;color:var(--accent)}
.pi{width:34px;height:34px;flex:0 0 34px;border-radius:12px;display:flex;align-items:center;justify-content:center;
background:linear-gradient(160deg,rgba(60,230,155,.22),rgba(11,38,28,.92));border:1px solid rgba(60,230,155,.30);
color:var(--accent);font-size:18px;font-weight:800;box-shadow:0 4px 14px rgba(47,209,138,.14)}
.brand small{display:block;font-size:10.5px;line-height:1.4;color:var(--dim2);font-weight:400;margin-top:3px;letter-spacing:.22px}
.ver{font-size:11px;font-weight:700;color:var(--accent);border:1px solid rgba(60,230,155,.28);border-radius:999px;
padding:5px 11px;background:rgba(60,230,155,.07);white-space:nowrap;letter-spacing:.02em}
.card{background:linear-gradient(180deg,rgba(22,56,43,.62),rgba(12,30,23,.80));border:1px solid var(--line);border-radius:var(--r)}
.score{display:flex;align-items:center;gap:16px;margin-bottom:12px;padding:16px 15px}
.ring{position:relative;width:96px;height:96px;flex:0 0 96px;border-radius:50%;
background:conic-gradient(var(--green) 306deg,rgba(255,255,255,.07) 306deg);display:flex;align-items:center;justify-content:center}
.ring:before{content:"";position:absolute;inset:6px;border-radius:50%;background:#08170f;border:1px solid rgba(255,255,255,.05)}
.ring b{position:relative;font-size:32px;line-height:1;color:var(--green);letter-spacing:-1px}
.ring i{position:absolute;bottom:15px;font-size:9px;color:var(--dim2);font-style:normal;letter-spacing:.04em}
.scinfo{min-width:0;flex:1}
.st{font-size:21px;font-weight:800;line-height:1.25;letter-spacing:-.2px}
.tip{font-size:11.5px;color:var(--dim);margin-top:5px;line-height:1.6;word-break:break-word}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}
.chip{font-size:11px;font-weight:600;padding:5px 9px;border-radius:999px;border:1px solid var(--line);color:var(--dim);
background:rgba(255,255,255,.02)}
.chip.ok{color:var(--green);border-color:rgba(60,230,155,.42);background:rgba(60,230,155,.09)}
.chip.warn{color:var(--yellow);border-color:rgba(255,207,107,.42);background:rgba(255,207,107,.08)}
.tabs{display:flex;gap:9px;margin:0 0 12px;position:sticky;top:0;z-index:6;padding:8px 0 9px;
background:linear-gradient(180deg,rgba(6,18,13,.97),rgba(6,18,13,.78))}
.tab{flex:1;font-family:inherit;font-size:15px;font-weight:800;letter-spacing:.02em;padding:10px 8px;
border:1px solid var(--line);border-radius:13px;background:rgba(255,255,255,.02);color:var(--dim);cursor:pointer}
.tab span{display:block;font-size:10px;font-weight:600;letter-spacing:.12em;text-transform:uppercase;color:var(--dim2);margin-top:3px}
.tab.on{color:#06251a;background:linear-gradient(180deg,#4beca5,#2fd18a);border-color:transparent;box-shadow:0 6px 18px rgba(47,209,138,.22)}
.tab.on span{color:rgba(6,37,26,.66)}
.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:11px}
.cell{min-width:0;padding:13px 14px 14px;background:linear-gradient(180deg,rgba(20,52,40,.50),rgba(10,26,19,.82));
border:1px solid var(--line);border-radius:var(--r);box-shadow:inset 0 1px 0 rgba(255,255,255,.035)}
.wide{grid-column:1/-1}
.k{font-size:13px;font-weight:600;color:#cfeede;letter-spacing:.2px;line-height:1.35}
.k .en{display:block;font-size:10px;font-weight:600;color:var(--dim2);letter-spacing:.09em;text-transform:uppercase;margin-top:3px}
.v{font-size:22px;font-weight:800;margin-top:8px;color:#f3fffa;letter-spacing:-.3px;line-height:1.24;
word-break:break-word;overflow-wrap:anywhere}
.v.big{font-size:26px}
.v.mid{font-size:18px;font-weight:700;letter-spacing:0}
.unit{font-size:11.5px;color:var(--dim);margin-top:5px}
.sub{font-size:11.5px;color:var(--dim);margin-top:6px;line-height:1.7;word-break:break-word}
.kver{display:inline-block;margin-left:8px;font-size:12px;font-weight:700;color:#9df0cd;
background:rgba(60,230,155,.10);border:1px solid rgba(60,230,155,.28);border-radius:8px;padding:1px 8px;
vertical-align:2px;letter-spacing:0}
.q{margin-left:8px;font-size:10px;font-weight:700;padding:1px 7px;border-radius:999px;border:1px solid var(--line2);
color:var(--accent);background:rgba(60,230,155,.08);vertical-align:2px;cursor:pointer;user-select:none}
.note{display:none;margin-top:9px;padding-top:9px;border-top:1px dashed rgba(255,255,255,.07);font-size:11.5px;line-height:1.7;color:var(--dim2)}
.cell.open .note,.log.open .note{display:block}
.cell.open .q{background:var(--accent);color:#06251a;border-color:transparent}
.note b{color:var(--dim);font-weight:600}
.ports{display:flex;flex-wrap:wrap;gap:6px;margin-top:9px;min-width:0}
.pt{font-size:12.5px;font-weight:700;padding:6px 0;flex:1 1 56px;min-width:56px;max-width:74px;text-align:center;border-radius:9px;
border:1px solid var(--line);color:var(--dim2);background:rgba(255,255,255,.015)}
.pt.on{color:var(--green);border-color:rgba(60,230,155,.42);background:rgba(60,230,155,.10)}
.pt.off{color:#ff9aa8;border-color:rgba(255,123,143,.40);background:rgba(255,107,138,.09)}
/* 端口不全通时的一行指引：不堆长说明，只指到该看哪一步 */
.ptip{flex:1 0 100%;margin-top:2px;font-size:11.5px;line-height:1.65;color:#ffd98a;
background:rgba(232,179,74,.08);border:1px solid rgba(232,179,74,.28);border-radius:9px;padding:7px 10px}
.badge{display:inline-block;margin-left:6px;font-size:10px;font-weight:700;color:var(--green);
padding:1px 7px;border-radius:999px;background:rgba(60,230,155,.12);border:1px solid rgba(60,230,155,.28);vertical-align:1px}
.log{margin-top:12px;padding:13px 14px;background:linear-gradient(180deg,rgba(20,52,40,.46),rgba(11,27,20,.80));
border:1px solid var(--line);border-radius:var(--r)}
.log h4{font-size:11.5px;color:var(--dim2);font-weight:700;margin:0 0 8px;letter-spacing:.06em}
.li{display:flex;gap:9px;font-size:12.5px;padding:6px 0;border-bottom:1px dashed rgba(255,255,255,.07);line-height:1.55}
.li:last-child{border-bottom:0}
.li .t{color:var(--dim2);flex:0 0 44px;font-variant-numeric:tabular-nums}
.li.bad{color:#ffc2cb}
.li.ok{color:#a6f2d5}
.alert{display:none;border-radius:var(--r);padding:12px 14px;font-size:13px;margin-bottom:12px;line-height:1.7;
background:rgba(255,107,138,.1);border:1px solid rgba(255,123,143,.42);color:#ffc2cb}
.alert b{color:var(--red)}
.nodewrap{display:flex;align-items:center;gap:9px;margin:0 0 12px}
.nodewrap label{font-size:12px;color:var(--dim);white-space:nowrap}
.nodewrap select{flex:1;min-width:0;background:var(--card);color:var(--text);border:1px solid var(--line);
border-radius:12px;padding:9px 11px;font-size:14px}
.bell{margin:0 0 12px;padding:11px 14px;font-size:12.5px;color:var(--dim2);cursor:pointer;user-select:none;
background:linear-gradient(180deg,rgba(20,52,40,.42),rgba(11,27,20,.78));border:1px solid var(--line);border-radius:var(--r)}
.bell.on{border-color:rgba(60,230,155,.42);color:#a6f2d5}
.bell b{font-size:13.5px;color:var(--accent);font-weight:700}
.diag .imp{margin-top:8px}
.diag .imp i{display:block;font-style:normal;font-size:12.5px;line-height:1.65;color:#ffd98a;padding-left:13px;position:relative;margin-top:5px}
.diag .imp i:before{content:"";position:absolute;left:3px;top:8px;width:5px;height:5px;border-radius:50%;background:var(--yellow)}
.diag .imp s{color:#a6f2d5;text-decoration:none;font-size:12.5px}
.foot{margin-top:16px;text-align:center;font-size:10.5px;color:#5b7b6f;line-height:1.9}
.foot .fd{margin-top:8px;text-align:left;color:#7fa898;font-size:11px}
.foot .fd summary{cursor:pointer;color:#9dc7b6;list-style:none;text-align:center;letter-spacing:.06em}
.foot .fd summary:before{content:"▸ ";color:var(--accent)}
.foot .fd[open] summary:before{content:"▾ "}
.foot .fd p,.foot .fd{line-height:1.75}
.sign{margin-top:10px;font-size:10.5px;letter-spacing:.18em;color:var(--accent);opacity:.85}
/* 在线率：官方在上（主，决定分数），本机记录在下（辅，仅参考） */
.rate{margin-top:9px}
.rate .rl{font-size:12.5px;font-weight:700;color:#cfeede;letter-spacing:.02em}
.rate .rl .ren{display:block;font-size:9.5px;font-weight:600;color:var(--dim2);letter-spacing:.08em;
text-transform:uppercase;margin-top:2px}
.rate .rv{font-size:34px;font-weight:800;letter-spacing:-1px;line-height:1.1}
.rate .rsc{display:inline-block;margin-left:10px;font-size:12px;font-weight:800;padding:2px 9px;
border-radius:999px;vertical-align:7px}
.rate.off{padding-bottom:11px;border-bottom:1px dashed rgba(255,255,255,.10)}
.rate.loc{margin-top:11px}
.rate.loc .rv2{font-size:19px;font-weight:700;color:#9dbdb0;letter-spacing:-.2px;margin-top:2px}
.rate .nu{font-size:11.5px;color:var(--dim);margin-top:5px;line-height:1.65}
.gap{margin-top:10px;font-size:11.5px;line-height:1.7;color:#a6f2d5;background:rgba(60,230,155,.07);
border:1px solid rgba(60,230,155,.20);border-radius:9px;padding:8px 10px}
/* 免责声明（非官方 / 不涉投资 / 不索取密钥） */
.legal{margin:0 0 11px;padding:9px 12px;border:1px solid rgba(60,230,155,.22);border-radius:12px;
background:rgba(60,230,155,.05);font-size:11px;line-height:1.75;color:#a6f2d5;letter-spacing:.02em}
.legal b{color:var(--accent);font-weight:700}
.legal .en{display:block;margin-top:4px;font-size:10px;line-height:1.7;color:#7fb59f;
letter-spacing:.01em;text-transform:none}
</style></head>
<body>
<div class="hd">
  <div class="brand"><span class="pi">&pi;</span><div>AihuNode<small>Love loves your node! · 手机看板 Phone board</small></div></div>
  <div class="ver" id="ver">--</div>
</div>
<div class="nodewrap" id="nodewrap" style="display:none">
  <label for="node">节点 Node</label>
  <select id="node"></select>
</div>
<div class="alert" id="alert" style="display:none"></div>
<div class="bell" id="bell"><b>🔔 开启掉线提醒</b>　Sound &amp; vibrate</div>
<div class="card score">
  <div class="ring" id="ring"><b id="sc">--</b><i id="scmax">满分 90</i></div>
  <div class="scinfo">
    <div class="st" id="state">连接中…</div>
    <div class="tip" id="report" style="display:none"></div>
    <div class="tip" id="uptime">core uptime --</div>
    <div class="tip" id="upd">--</div>
  </div>
</div>
<div class="chips" id="chips"></div>
<div class="tabs">
  <button class="tab on" id="tab1" onclick="setPage(1)">总览<span>Overview</span></button>
  <button class="tab" id="tab2" onclick="setPage(2)">明细<span>Details</span></button>
</div>
<div class="page" id="p1">
<div class="grid">
  <div class="cell"><div class="k">链上高度<span class="en">Network height</span></div><div class="v mid" id="net">--</div></div>
  <div class="cell"><div class="k">本机高度<span class="en">Local height</span></div><div class="v mid" id="loc">--</div></div>
  <div class="cell"><div class="k">落后<span class="en">Blocks behind</span></div><div class="v" id="lag">--</div></div>
  <div class="cell"><div class="k">Peer 连接<span class="en">Peers</span></div><div class="v" id="peer">--</div></div>
  <div class="cell wide"><div class="k">出站 / 入站<span class="en">Outbound / Inbound</span></div><div class="v mid" id="pio">--</div></div>
  <div class="cell wide"><div class="k">在线率<span class="en">Online rate · official first, local below</span></div>
    <div class="rate off">
      <div class="rl">官方在线率 · 90 天<span class="ren">Official 90-day uptime · this one counts</span></div>
      <div><span class="rv" id="up30">--</span><span class="rsc" id="up30sc" style="display:none"></span></div>
      <div class="nu" id="up30u">Pi 官方口径 · 取值 --</div>
    </div>
    <div class="rate loc">
      <div class="rl">本机记录 · 30 天（只看你本机有记录的日子，不计分）<span class="ren">Local records · reference only, not scored</span></div>
      <div class="rv2" id="up30l">--</div>
      <div class="nu" id="up30s">--</div>
    </div>
    <div class="gap" id="up30g" style="display:none"></div></div>
  <div class="cell wide"><div class="k">连续运转<span class="en">Continuous uptime · node container</span></div>
    <div class="v" id="upt">--</div>
    <div class="unit" id="uptu">节点容器 · Node container</div>
    <div class="sub" id="upts">--</div></div>
  <div class="cell wide"><div class="k">应用工作台<span class="en">SoloHost workbench</span></div>
    <div class="v mid" id="solo">--</div></div>
  <div class="cell wide diag"><div class="k">状态诊断<span class="en">Diagnosis · Improve</span></div>
    <div class="imp" id="imp">--</div>
    <div class="tip">扣分来自上次体检。在线率分档：≥99→5 分 · ≥95→4 · ≥90→3 · ≥85→2 · ≥75→1，低于 75 不得分（与体检报告同一口径）</div></div>
</div>
</div>
<div class="page" id="p2" style="display:none">
<div class="grid">
  <div class="cell wide"><div class="k">十个端口<span class="en">Public ports 31400-31409</span><span class="q">说明</span><span class="badge" id="pok">-</span></div>
    <div class="ports" id="ports"></div>
    <div class="note"><b>说明</b> · 31400–31409 是 Pi 节点的通信口，绿色=公网可达。端口开放、容器监听、公网可达是三件事，本页只报「公网可达」。</div></div>
  <div class="cell wide"><div class="k">Docker 引擎 <span class="kver" id="v-dk">--</span><span class="q">说明</span><span class="en">Docker engine</span></div>
    <div class="v big" id="dk">--</div>
    <div class="sub" id="dkd">--</div>
    <div class="note"><b>说明</b> · 引擎（29.x）与外壳 Docker Desktop（4.x）是两套独立编号，互不对应；看「运行中」即可。</div></div>
  <div class="cell wide"><div class="k">Core <span class="kver" id="v-core">--</span><span class="q">说明</span><span class="en">Pi node core</span></div>
    <div class="v big" id="core">--</div>
    <div class="note"><b>说明</b> · “已同步”表示本机高度追平链上高度；落后持续大于 0 才需要处理。</div></div>
  <div class="cell wide"><div class="k">Pi Desktop <span class="kver" id="v-desk">--</span><span class="q">说明</span><span class="en">Desktop client</span></div>
    <div class="v big" id="desk">--</div>
    <div class="note"><b>说明</b> · 桌面端只负责界面与守护，版本高低不影响节点出块。</div></div>
  <div class="cell"><div class="k">CPU<span class="en">Usage</span></div><div class="v" id="cpu">--</div></div>
  <div class="cell"><div class="k">RAM<span class="en">Memory</span></div><div class="v" id="ram">--</div></div>
  <div class="cell wide"><div class="k">磁盘<span class="en">Disk</span><span class="q">说明</span></div><div class="v mid" id="disk">--</div>
    <div class="note"><b>说明</b> · CPU 长期高于 60%、内存高于 80% 说明机器吃力；磁盘剩余低于 10% 会拖慢 Docker 写入。</div></div>
</div>
<div class="log">
  <h4>最近告警 Recent alerts · 桌面端每轮检测 <span class="q">说明</span></h4>
  <div class="note" style="margin:0 0 8px;padding:0;border:0"><b>说明</b> · 每轮体检写一条；红色=需要处理，绿色=已恢复或正常。</div>
  <div id="logs"><div class="li"><span>暂无 · none</span></div></div>
</div>
</div>
<div class="foot">
<div class="legal"><b>非 Pi 官方产品</b> · 不涉及投资 / 质押 / 理财 · 不索取助记词与私钥<span class="en">Independent third-party tool · not affiliated with the Pi Core Team · no investment, staking or yield · never asks for your wallet passphrase or private key</span></div>
只读 · 每 5 秒自动刷新 · 关掉桌面端本页即失效
<details class="fd"><summary>卡片口径说明</summary>
只读：不运行节点、不改配置、不碰端口与隧道。分数与桌面圆环同源，优先用完整体检报告（18 小项），没跑报告时用快速分（5 大项）。
</details>
<div class="sign">AihuNode 爱护节点 · 王晟阳</div>
</div>
<script>
var K = (new URLSearchParams(location.search)).get('k') || '';
var SEL = '0';
try { SEL = localStorage.getItem('aihunode_node') || '0'; } catch(e) { SEL = '0'; }
function q(id){return document.getElementById(id);}
function esc(s){return String(s===undefined||s===null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}

/* ---- 掉线提醒：响铃 + 振动（浏览器要求先有一次点击授权） ---- */
var ALERT_ON = false, BAD = false, LAST_RING = 0, ACTX = null;
try { ALERT_ON = localStorage.getItem('aihunode_alert') === '1'; } catch(e){}
function bellUI(){
  var b = q('bell');
  if (!b) return;
  b.className = 'bell' + (ALERT_ON ? ' on' : '');
  b.innerHTML = ALERT_ON
    ? '<b>🔔 提醒已开启</b>　掉线会响铃 + 振动（点这里关闭）'
    : '<b>🔔 开启掉线提醒</b>　Sound &amp; vibrate';
}
function ring(times){
  var n = times || 3;
  try {
    if (!ACTX) ACTX = new (window.AudioContext || window.webkitAudioContext)();
    if (ACTX.state === 'suspended') ACTX.resume();
    for (var i = 0; i < n; i++){
      var t0 = ACTX.currentTime + i * 0.45;
      var o = ACTX.createOscillator(), g = ACTX.createGain();
      o.type = 'sine'; o.frequency.setValueAtTime(i === 0 ? 880 : 660, t0);
      g.gain.setValueAtTime(0.0001, t0);
      g.gain.exponentialRampToValueAtTime(0.35, t0 + 0.05);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.35);
      o.connect(g); g.connect(ACTX.destination);
      o.start(t0); o.stop(t0 + 0.4);
    }
  } catch(e){}
  try { if (navigator.vibrate) navigator.vibrate([300, 150, 300, 150, 300]); } catch(e){}
}
q('bell') && (q('bell').onclick = function(){
  ALERT_ON = !ALERT_ON;
  try { localStorage.setItem('aihunode_alert', ALERT_ON ? '1' : '0'); } catch(e){}
  if (ALERT_ON) ring(1);          // 这一次点击同时用于解锁音频
  bellUI();
});
bellUI();

function paint(d){
  q('ver').textContent = (d.remote && d.node_name)
    ? (d.node_name + ' · ' + (d.version || '')) : (d.version || '--');
  var iss = d.issues || [];
  if (iss.length){
    q('alert').style.display = 'block';
    q('alert').innerHTML = '<b>现在有问题 · Needs attention</b><br>' +
      iss.map(function(x){ return esc(x.zh) + ' · ' + esc(x.en); }).join('<br>');
  } else {
    q('alert').style.display = 'none';
    q('alert').innerHTML = '';
  }
  /* 掉线提醒：状态变坏立即响，持续坏着每 60 秒再响一次 */
  var bad = iss.length > 0;
  if (bad && ALERT_ON){
    var now = Date.now();
    if (!BAD || now - LAST_RING > 60000){ ring(3); LAST_RING = now; }
    document.title = '⚠ ' + (iss[0].zh || '节点异常');
  } else if (bad){
    document.title = '⚠ ' + (iss[0].zh || '节点异常');
  } else {
    document.title = 'AihuNode · 手机看板';
  }
  BAD = bad;
  var al = d.alerts || [];
  q('logs').innerHTML = al.length ? al.map(function(a){
    return '<div class="li ' + (a.ok?'ok':'bad') + '"><span class="t">' + esc(a.t) +
      '</span><span>' + esc(a.zh) + ' · ' + esc(a.en) + '</span></div>';
  }).join('') : '<div class="li"><span>暂无 · none</span></div>';
  var s = d.score;
  q('sc').textContent = (s===null||s===undefined) ? '--' : s;
  q('scmax').textContent = '满分 ' + (d.score_max || 90);
  var rp = d.report, qk = d.quick, kd = d.score_kind || 'quick';
  if (kd === 'report' && rp){
    q('report').style.display = 'block';
    q('report').innerHTML = '口径：评估报告（18 小项）' + (rp.at ? ' · ' + esc(rp.at) : '') +
      (qk !== null && qk !== undefined && qk !== d.score
        ? '　<span style="color:#6b8b7e">快速分 quick ' + qk + '</span>' : '');
  } else if (rp && rp.score !== null && rp.score !== undefined){
    q('report').style.display = 'block';
    q('report').innerHTML = '评估报告 Report <b>' + rp.score + '</b>/' + (rp.max || 90) +
      (rp.at ? ' · ' + esc(rp.at) : '') + ' <span style="color:#6b8b7e">（18 小项口径）</span>';
  } else {
    q('report').style.display = 'block';
    q('report').innerHTML = '<span style="color:#6b8b7e">口径：快速分（5 大项，未跑完整体检）</span>';
  }
  q('state').textContent = d.state_text || '--';
  q('uptime').textContent = d.uptime_start ? ('节点自 ' + d.uptime_start + ' 起连续运行') : 'core uptime ' + (d.uptime || '--');
  q('upd').textContent = '更新 ' + (d.ts_text || '--');
  q('net').textContent = d.chain || '--';
  q('loc').textContent = d.local || '--';
  q('lag').textContent = (d.lag===null||d.lag===undefined) ? '--' : (d.lag + ' blocks');
  q('peer').textContent = d.peer || '--';
  q('pio').textContent = d.peer_split || '--';
  var u30 = d.up30 || {};
  /* V1.66.73：官方在上（决定分数）、本机在下（仅参考）。两个数各自带来源与时间，不再混排 */
  var off = (u30.official === null || u30.official === undefined) ? null : u30.official;
  var loc = (u30.pct === null || u30.pct === undefined) ? null : u30.pct;
  if (off !== null){
    q('up30').textContent = off.toFixed(1) + '%';
    var offcol = (off >= 99) ? 'var(--green)' : ((off >= 90) ? 'var(--yellow)' : 'var(--red)');
    q('up30').style.color = offcol;
    if (u30.official_score !== null && u30.official_score !== undefined){
      var sccol = (u30.official_score >= 4) ? 'var(--green)'
                : ((u30.official_score >= 3) ? 'var(--yellow)' : 'var(--red)');
      q('up30sc').textContent = u30.official_score + ' / 5 分';
      q('up30sc').style.color = sccol;
      q('up30sc').style.border = '1px solid ' + sccol;
      q('up30sc').style.background = 'rgba(255,255,255,.04)';
      q('up30sc').style.display = 'inline-block';
    } else {
      q('up30sc').style.display = 'none';
    }
    q('up30u').textContent = 'Pi 官方口径（同 Pi Desktop「问题排查」）· 取值 ' + (u30.official_at || '--');
  } else {
    q('up30').textContent = '取不到';
    q('up30').style.color = 'var(--dim)';
    q('up30sc').style.display = 'none';
    q('up30u').textContent = '本次未取到官方值 · 以体检报告为准';
  }
  if (loc !== null){
    q('up30l').textContent = (loc >= 99.95) ? '100%　全部在线' : (loc.toFixed(1) + '%');
    q('up30s').textContent = '体检历史 · 近 30 天 · 样本 ' + (u30.days || 0) + ' 天'
      + (u30.src ? '（' + u30.src + '）' : '');
  } else {
    q('up30l').textContent = '--';
    q('up30s').textContent = '本机记录积累中 · collecting';
  }
  if (off !== null && loc !== null && Math.abs(off - loc) >= 3){
    q('up30g').style.display = 'block';
    q('up30g').textContent = '两个数不是一回事：官方 90 天含更早历史，本机只记录了 '
      + (u30.days || 0) + ' 天，所以本机数偏高。计分只看上面的官方值。';
  } else {
    q('up30g').style.display = 'none';
  }
  /* 连续运转：节点容器时长 + 自哪天开始；守护神自身时长单列，避免两个数看着打架 */
  if (d.uptime_long && d.uptime_long !== '--'){
    q('upt').textContent = d.uptime_long;
    q('upts').textContent = '自 ' + (d.uptime_start || '--') + ' 起；守护神本次已运行 '
      + (d.app_uptime || '--') + '（两个时长口径不同，各自独立计时）';
  } else {
    q('upt').textContent = '--'; q('upts').textContent = d.app_uptime ? ('守护神本次已运行 ' + d.app_uptime) : '--';
  }
  var sh = d.solohost || {};
  var v3 = d.versions || {};
  q('v-dk').textContent = 'v' + (v3.docker || '--');
  q('dkd').textContent = '外壳 Docker Desktop ' + (v3.ddesk && v3.ddesk !== '--' ? v3.ddesk : '--')
    + '（引擎与外壳两套编号，互不对应）';
  q('v-core').textContent = v3.core || '--';  q('v-desk').textContent = 'v' + (v3.desktop || '--');
  q('dk').textContent = d.docker_ok ? 'Docker 运行中' : 'Docker 未运行';
  q('dk').style.color = d.docker_ok ? '' : 'var(--red)';
  q('core').textContent = d.core_running ? 'Core 已同步' : 'Core 未运行';
  q('core').style.color = d.core_running ? '' : 'var(--red)';
  var dk_on = (v3.desktop && v3.desktop !== '--');
  q('desk').textContent = dk_on ? 'Pi Desktop 已安装' : 'Pi Desktop 未安装';
  q('desk').style.color = dk_on ? '' : 'var(--red)';
  function st(v){ return (v === 'ok'); }
  var parts = [];
  var s1 = sh.studio, s2 = sh.solo, sp = sh.port;
  parts.push('工作台 ' + (s1 === 'ok' ? 'On' : (s1 ? 'Weak' : '--')));
  parts.push('SoloHost ' + (s2 === 'ok' ? 'On' : (s2 ? 'Weak' : '--')));
  if (sp === true) parts.push('端口 OK');
  else if (sp === false) parts.push('端口不通');
  q('solo').textContent = parts.join(' · ');
  var good = st(s1) && st(s2) && (sp !== false);
  q('solo').style.color = good ? 'var(--green)' : (((s1 === 'fail') || (s2 === 'fail') || (sp === false)) ? 'var(--red)' : 'var(--dim)');
  var imp = d.improve || [];
  q('imp').innerHTML = imp.length ? imp.map(function(x){
    return '<i>' + esc(x.zh) + (x.note ? '　' + esc(x.note) : '') + '</i>';
  }).join('') : '<s>暂无扣分项 · all good</s>';
  q('pok').textContent = (d.port_ok||0) + '/10';
  var h = '';
  for (var i=0;i<10;i++){
    var ok = (d.ports && d.ports[i]);
    h += '<span class="pt' + (ok?' on':' off') + '">' + (31400+i) + '</span>';
  }
  var pok = (d.port_ok || 0);
  if (pok < 10){
    h += '<div class="ptip">有 ' + (10 - pok) + ' 个口不通。先回电脑上「体检 → 端口」，那边会写明是'
      + '「容器没监听」「防火墙拦了」还是「路由没转发」——三种修法不一样，别一上来就折腾路由器。</div>';
  }
  q('ports').innerHTML = h;
  q('cpu').textContent = d.cpu || '--';
  q('ram').textContent = d.ram || '--';
  q('disk').textContent = d.disk || '--';
  var c = '';
  (d.chips||[]).forEach(function(x){
    c += '<span class="chip ' + (x.tone||'') + '">' + x.t + '</span>';
  });
  q('chips').innerHTML = c;
  var col = (s>=80)?'var(--green)':((s>=60)?'var(--yellow)':'var(--red)');
  /* 五行相生：健康=木（绿）· 需改进=土（琥珀）· 异常=火（红）；背景光晕与 π 水印跟着主色走 */
  var glow = (s>=80) ? 'rgba(46,214,143,.16)' : ((s>=60) ? 'rgba(232,179,74,.15)' : 'rgba(255,107,138,.16)');
  var _rs = document.documentElement.style;
  _rs.setProperty('--accent', col); _rs.setProperty('--glow', glow);
  var sMax = (d.score_max || 90) || 90;
  var pct = Math.max(0, Math.min(1, (s || 0) / sMax));
  var deg = (pct * 360).toFixed(0) + 'deg';
  q('ring').style.background = 'conic-gradient(' + col + ' ' + deg + ', rgba(255,255,255,.07) ' + deg + ')';
  q('sc').style.color = col;
  q('state').style.color = col;
}
function sessParam(){ return SESS ? ('&s=' + encodeURIComponent(SESS)) : ''; }
function statusUrl(){
  if (SEL && SEL !== '0')
    return '/api/proxy?k=' + encodeURIComponent(K) + '&n=' + SEL + '&t=' + Date.now() + sessParam();
  return '/api/status?k=' + encodeURIComponent(K) + '&t=' + Date.now() + sessParam();
}
/* V1.66.58：Pi 登录门禁 —— 没有本地访问码时，用 Pi Browser 里的 Pi 账号登录，服务端拿官方 /v2/me 验证 */
/* V1.66.63：会话号放 localStorage 走 ?s=，不依赖 cookie（Pi Browser 容器里 cookie 会被当第三方丢掉） */
var SESS = '';
try { SESS = localStorage.getItem('aihunode_s') || ''; } catch (e) { SESS = ''; }
var GATED = false;
function gateMsg(t){ var m = document.getElementById('pimsg'); if (m) m.textContent = t || ''; }
function gateShow(){
  GATED = true;
  var g = document.getElementById('gate');
  if (!g){ setTimeout(gateShow, 150); return; }   /* 脚本在 #gate 之前执行，等它解析出来 */
  g.style.display = 'block';
}
function gateHide(){ GATED = false; document.getElementById('gate').style.display = 'none'; }
var PI_INITED = false;
async function piLogin(){
  gateMsg('');
  if (!window.Pi || !window.Pi.authenticate){
    gateMsg('这里没有 Pi 身份：请用 Pi Browser 打开这条链接。');
    return;
  }
  if (!PI_INITED){
    gateMsg('正在与 Pi 握手…');
    try { await Pi.init({ version: '2.0', sandbox: __SB__ }); PI_INITED = true; }
    catch (e){ gateMsg('Pi 初始化失败：' + ((e && e.message) ? e.message : '重试一次')); return; }
  }
  gateMsg('正在向 Pi 申请登录…手机上会弹授权框，请点 Allow');
  var _to = setTimeout(function(){
    gateMsg('Pi 在 20 秒内没有回应。三个前提缺一不可：① 在 Pi Browser 里打开；② 从这个 App 的入口进入，不要手输网址；③ 浏览器里已登录 Pi 账号。');
  }, 20000);
  try {
    var a = await Pi.authenticate(['username'], function(){});
    clearTimeout(_to);
    gateMsg('身份已拿到，正在核对白名单…');
    var r = await fetch('/api/piauth', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: a && a.accessToken }) });
    var j = await r.json();
    if (j && j.ok){
      if (j.s){ SESS = j.s; try { localStorage.setItem('aihunode_s', SESS); } catch (e) {} }
      gateHide(); gateMsg(''); tick();
    }
    else { gateMsg((j && j.why) ? j.why : '这个 Pi 账号不在白名单里'); }
  } catch (e){
    clearTimeout(_to);
    gateMsg('登录失败或取消：' + ((e && e.message) ? e.message : '重试一次'));
  }
}
/* V1.66.60：#gate 这段 DOM 定义在脚本之后，这里直接绑会拿到 null 并把后面的取数全打断 */
function loadNodes(){
  fetch('/api/nodes?k=' + encodeURIComponent(K) + sessParam())
    .then(function(r){ return r.json(); })
    .then(function(d){
      var ns = d.nodes || [];
      if (ns.length <= 1){ q('nodewrap').style.display = 'none'; return; }
      q('node').innerHTML = ns.map(function(n){
        return '<option value="' + n.i + '">' + esc(n.name) + '</option>';
      }).join('');
      q('node').value = SEL;
      q('nodewrap').style.display = 'flex';
      q('node').onchange = function(){
        SEL = this.value;
        try { localStorage.setItem('aihunode_node', SEL); } catch(e){}
        tick();
      };
    })
    .catch(function(){});
}
function tick(){
  if (GATED) return;
  fetch(statusUrl())
    .then(function(r){
      if (r.status === 401){
        SESS = ''; try { localStorage.removeItem('aihunode_s'); } catch (e) {}
        gateShow(); throw 'gate';
      }
      if(!r.ok) throw 0; return r.json();
    })
    .then(function(d){
      if (d && d.err){
        q('state').textContent = (d.node_name ? d.node_name + ' · ' : '') + (d.err || '远端不可达');
        q('state').style.color = 'var(--red)';
        if (ALERT_ON){ var n3 = Date.now(); if (!BAD || n3 - LAST_RING > 60000){ ring(2); LAST_RING = n3; } }
        return;
      }
      if (d && d.node_name && SEL !== '0') d.version = d.version || '';
      paint(d);
    })
    .catch(function(){
      if (GATED) return;
      q('state').textContent = '与桌面端断开';
      q('state').style.color='var(--red)';
      document.title = '⚠ 与桌面端断开';
      if (ALERT_ON){ var n2 = Date.now(); if (!BAD || n2 - LAST_RING > 60000){ ring(3); LAST_RING = n2; } }
    });
}
/* 明细页：点卡片「说明」展开解释，再点收起 */
document.addEventListener('click', function(e){
  var el = e.target;
  while (el && el !== document.body){
    if (el.className && String(el.className).indexOf('note') === 0) return;
    if (el.classList && (el.classList.contains('cell') || el.classList.contains('log'))){
      if (el.querySelector('.note')) el.classList.toggle('open');
      return;
    }
    el = el.parentNode;
  }
});
/* 左右滑动翻页：总览 ←→ 明细 */
var _sx = 0, _sy = 0, _st = 0;
document.addEventListener('touchstart', function(e){
  if (e.touches.length !== 1) return;
  _sx = e.touches[0].clientX; _sy = e.touches[0].clientY; _st = Date.now();
}, { passive: true });
document.addEventListener('touchend', function(e){
  var t = e.changedTouches[0]; if (!t) return;
  var dx = t.clientX - _sx, dy = t.clientY - _sy;
  if (Date.now() - _st > 900) return;
  if (Math.abs(dx) < 70 || Math.abs(dy) > 90) return;
  var onP2 = q('p2') && q('p2').style.display !== 'none';
  if (dx < 0 && !onP2) setPage(2);
  else if (dx > 0 && onP2) setPage(1);
}, { passive: true });
function setPage(n){
  var a = q('p1'), b = q('p2'), t1 = q('tab1'), t2 = q('tab2');
  if (a) a.style.display = (n === 1) ? 'block' : 'none';
  if (b) b.style.display = (n === 2) ? 'block' : 'none';
  if (t1) t1.className = 'tab' + (n === 1 ? ' on' : '');
  if (t2) t2.className = 'tab' + (n === 2 ? ' on' : '');
  try { localStorage.setItem('aihunode_p', String(n)); } catch(e){}
  try { window.scrollTo(0, 0); } catch(e){}
}
function boot(){ loadNodes(); tick(); setInterval(tick, 5000);
  var p = 1; try { p = parseInt(localStorage.getItem('aihunode_p') || '1', 10) || 1; } catch(e){}
  setPage(p === 2 ? 2 : 1);
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
</script>
<script src="https://sdk.minepi.com/pi-sdk.js"></script>
<div id="gate" style="display:none;position:fixed;left:0;top:0;right:0;bottom:0;z-index:9;
background:radial-gradient(800px 400px at 50% -10%,rgba(46,214,143,.20),transparent 62%),linear-gradient(180deg,#0a1c14,#040e09);
padding:44px 20px;text-align:center">
  <div style="position:absolute;left:50%;top:36%;transform:translate(-50%,-50%);font-size:80vmin;line-height:1;
    font-weight:700;color:#3ce69b;opacity:.06;pointer-events:none">π</div>
  <div style="font-size:26px;font-weight:800;color:#3ce69b;letter-spacing:.3px">AihuNode · 爱护节点</div>
  <div style="font-size:12px;color:#8fb3a5;margin-top:8px;letter-spacing:.04em">Love loves your node!</div>
  <div style="font-size:13px;color:#8fb3a5;margin-top:22px;line-height:1.75">这个看板只对白名单里的 Pi 账号开放<br>Whitelisted Pi accounts only</div>
  <button id="pibtn" style="margin-top:28px;padding:15px 30px;font-size:17px;font-weight:800;
    border:0;border-radius:14px;background:linear-gradient(180deg,#48eda4,#2fd18a);color:#052219;
    box-shadow:0 8px 26px rgba(47,209,138,.28)">用 Pi 账号登录</button>
  <div id="pimsg" style="font-size:13px;color:#ffcf6b;margin-top:16px;line-height:1.7"></div>
  <div id="pienv" style="font-size:11px;color:#5f7d72;margin-top:14px;line-height:1.6;word-break:break-all"></div>
  <div style="font-size:12px;color:#5f7d72;margin-top:30px;line-height:1.7">必须在 Pi Browser 里打开；普通浏览器没有 Pi 身份，打不开。</div>
</div>
<script>
(function(){
  var b = document.getElementById('pibtn');
  if (b) b.onclick = piLogin;
  var e = document.getElementById('pienv');
  if (e) e.textContent = '当前环境 ' + (navigator.userAgent || '').slice(0, 96);
  /* V1.66.61：家里局域网是 http，公网域名一律走 https（Pi 登录只认安全页面） */
  var h = location.hostname || '';
  if (location.protocol === 'http:' && h.indexOf('aihunode') !== -1){
    location.replace('https://' + location.host + location.pathname + location.search);
  }
})();
</script>
</body></html>
"""


class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _deny_json(self, code, d):
        body = json.dumps(d, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:  # noqa: BLE001
            pass

    def _sess_user(self, srv):
        """V1.66.58：Pi 登录会话（cookie pn=xxx），过期自动失效。"""
        ck = self.headers.get("Cookie") or ""
        sid = ""
        for part in ck.split(";"):
            p = part.strip()
            if p.startswith("pn="):
                sid = p[3:]
                break
        if not sid:      # V1.66.63：Pi Browser 容器里是第三方上下文，cookie 常被丢，改走 ?s= 会话号
            try:
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                sid = str((q.get("s") or [""])[0] or "")
            except Exception:  # noqa: BLE001
                sid = ""
        if not sid:
            return ""
        ent = (getattr(srv, "sess", {}) or {}).get(sid)
        if not ent:
            return ""
        name, exp = ent[0], ent[1]
        if exp and exp < time.time():
            try:
                srv.sess.pop(sid, None)
            except Exception:  # noqa: BLE001
                pass
            return ""
        return name

    def _deny(self, code, msg):
        body = (msg or "").encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:  # noqa: BLE001
            pass

    def _nocode(self):
        """V1.66.71：没带访问码时给一张人话页面，不再回一行英文。"""
        body = _NOCODE.encode("utf-8")
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:  # noqa: BLE001
            pass

    def do_GET(self):  # noqa: N802
        srv = getattr(self, "server", None)
        if srv is None:
            return
        u = urllib.parse.urlsplit(self.path)
        k = (urllib.parse.parse_qs(u.query).get("k") or [""])[0]
        # V1.66.74：Pi 平台域名验证文件 —— 公开可读，不校验访问码（平台校验器不会带 k）
        if u.path in ("/validation-key.txt", "/pi-validation-key.txt",
                      "/.well-known/validation-key.txt", "/.well-known/pi-validation-key.txt"):
            body = (getattr(srv, "pi_key", "") or "").strip().encode("utf-8")
            if not body:
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:  # noqa: BLE001
                pass
            return
        gate = getattr(srv, "gate", None) or {}
        sess_user = self._sess_user(srv)
        if k != srv.token:
            _is_page = u.path in ("/", "/index.html")
            if gate.get("on"):
                if sess_user:
                    pass
                elif _is_page:
                    # V1.66.59：页面外壳放行（里面只有登录遮罩），数据接口照样拦
                    pass
                else:
                    # 访问码不对且没有 Pi 会话：只说没权限，不透露任何节点信息
                    self._deny_json(401, {"need": "pi", "why": "需要 Pi 账号登录"})
                    return
            else:
                self._nocode()
                return
        if u.path in ("/", "/index.html"):
            _sb = "true" if getattr(srv, "sandbox", True) else "false"
            body = _PAGE.replace("__SB__", _sb).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:  # noqa: BLE001
                pass
            return
        if u.path == "/api/status":
            try:
                d = srv.snapshot() or {}
            except Exception as e:  # noqa: BLE001
                d = {"err": str(e)[:60]}
            self._json(d)
            return
        if u.path == "/api/nodes":
            # 只给名字，不给地址和访问码
            names = []
            try:
                for i, n in enumerate((srv.nodes or [])() if getattr(srv, "nodes", None) else []):
                    names.append({"i": i, "name": str(n.get("name") or ("node %d" % i))[:40]})
            except Exception:  # noqa: BLE001
                names = []
            self._json({"nodes": names})
            return
        if u.path == "/api/proxy":
            # 只读转发：目标地址来自桌面端配置，不接受请求方指定的 URL
            idx = (urllib.parse.parse_qs(u.query).get("n") or ["0"])[0]
            d = {}
            name = ""
            try:
                nodes = (srv.nodes or [])() if getattr(srv, "nodes", None) else []
                item = nodes[int(idx)]
                name = str(item.get("name") or "")
                url = str(item.get("url") or "")
                if not url.startswith("http://"):
                    raise ValueError("only http")
                d = json.loads(_fetch(url, timeout=3.0))
                d["node_name"] = name
                d["remote"] = True
            except Exception as e:  # noqa: BLE001
                d = {"err": "远端不可达 · remote unreachable", "detail": str(e)[:60],
                     "node_name": name, "remote": True}
            self._json(d)
            return
        self._deny(404, "404 not found")

    def _json(self, d):
        body = json.dumps(d, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:  # noqa: BLE001
            pass

    # V1.66.58：唯一的写入入口是「用 Pi 账号登录」，它只换会话、不碰节点
    def do_POST(self):  # noqa: N802
        srv = getattr(self, "server", None)
        u = urllib.parse.urlsplit(self.path) if srv is not None else None
        if srv is None or u.path != "/api/piauth":
            self._deny(405, "405 read-only")
            return
        gate = getattr(srv, "gate", None) or {}
        if not gate.get("on"):
            self._deny(405, "405 read-only")
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(n, 4096)).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            self._deny_json(400, {"ok": False, "why": "请求体读不了"})
            return
        try:
            tok = str((json.loads(raw) or {}).get("token") or "").strip()
        except Exception:  # noqa: BLE001
            tok = ""
        if not tok:
            self._deny_json(400, {"ok": False, "why": "没有拿到 Pi 令牌"})
            return
        try:
            me = _pi_me(tok)
        except Exception as e:  # noqa: BLE001
            self._deny_json(200, {"ok": False, "why": "官方校验没通：%s" % str(e)[:60]})
            return
        un = str((me or {}).get("username") or "").strip().lower()
        allow = [str(x).strip().lower() for x in (gate.get("allow") or []) if str(x).strip()]
        if not un:
            self._deny_json(403, {"ok": False, "why": "Pi 没给用户名，拒绝"})
            return
        if un not in allow:
            self._deny_json(403, {"ok": False, "why": "这个 Pi 账号不在白名单：@%s" % un})
            return
        sid = "%032x" % random.getrandbits(128)
        try:
            srv.sess[sid] = (un, time.time() + 12 * 3600)
        except Exception:  # noqa: BLE001
            pass
        body = json.dumps({"ok": True, "username": un, "s": sid}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Set-Cookie", "pn=%s; Path=/; Max-Age=43200; SameSite=Lax" % sid)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:  # noqa: BLE001
            pass

    do_PUT = do_POST
    do_DELETE = do_POST
    do_PATCH = do_POST


_VIRT_HINT = ("docker", "veth", "wsl", "vethernet", "vmware", "virtualbox",
              "hyper-v", "loopback", "tap", "tun", "wireguard", "wg", "utun")


def _pi_me(token, timeout=8.0):
    """V1.66.58：拿 Pi 官方 /v2/me 校验 Pi Browser 给的 accessToken，只取 username。"""
    req = urllib.request.Request(
        "https://api.minepi.com/v2/me",
        headers={"Authorization": "Bearer " + str(token),
                 "Accept": "application/json",
                 "User-Agent": "AihuNodePhoneView/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _fetch(url, timeout=3.0):
    """只读取一次远端 /api/status。地址来自桌面端配置，不接受外部传入。"""
    req = urllib.request.Request(url, headers={"User-Agent": "AihuNodePhoneView/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def lan_ip():
    """取本机局域网 IP。

    V1.66.45 修正：原来会挑到 Docker 网桥（172.18.0.1），手机根本连不上。
    这里先按网卡名过滤虚拟/隧道网卡，再按网段（192.168 / 10 / 172.16-31）挑。
    """
    best = ""
    try:
        import psutil
        cands = []
        for name, addrs in psutil.net_if_addrs().items():
            lname = name.lower()
            if any(h in lname for h in _VIRT_HINT):
                continue
            for a in addrs:
                ip = str(getattr(a, "address", "") or "")
                if not ip.count(".") == 3 or ip.startswith(("127.", "0.")):
                    continue
                score = 0
                if ip.startswith("192.168."):
                    score = 3
                elif ip.startswith("10."):
                    score = 2
                elif ip.startswith("172."):
                    try:
                        _n = int(ip.split(".")[1])
                        score = 2 if 16 <= _n <= 31 else 0
                    except (IndexError, ValueError):
                        score = 0
                else:
                    score = 1
                cands.append((score, ip))
        cands.sort(reverse=True)
        if cands and cands[0][0] > 0:
            return cands[0][1]
    except Exception:  # noqa: BLE001
        pass
    try:
        for name in socket.gethostbyname_ex(socket.gethostname())[2]:
            if name.startswith(("192.168.", "10.", "172.")):
                return name
            best = best or name
    except Exception:  # noqa: BLE001
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.4)
        s.connect(("127.0.0.1", 9))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:  # noqa: BLE001
        pass
    return best or "127.0.0.1"


class PhoneView(object):
    """手机只读看板服务。start() 起线程，stop() 干净收掉。"""

    def __init__(self, snapshot, token, port=8787, nodes=None, gate=None, sandbox=True, pi_key=""):
        self.snapshot = snapshot
        self.token = str(token or "")
        self.pi_key = str(pi_key or "")   # V1.66.74：Pi 平台域名验证 key（公开可读）
        self.want_port = int(port or 8787)
        self.nodes = nodes          # V1.66.47：返回远端节点列表 [{"name","url"}] 的回调
        self.gate = gate or {}      # V1.66.58：{"on":bool,"allow":[Pi 用户名...]}
        self.sandbox = bool(sandbox)  # V1.66.71：Pi SDK 沙盒标志，可配
        self.sess = {}              # session -> (username, exp)
        self.port = 0
        self._srv = None
        self._th = None
        # V1.66.74：偶发「进程在、端口没在听」的探活与自愈
        self.heals = 0
        self.down_count = 0
        self.last_ok = 0.0
        self._wd_stop = False
        self._wd_th = None

    @property
    def running(self):
        return self._srv is not None

    def _bind(self, p):
        """按端口 p 建服务并挂上最新快照；端口被占直接抛 OSError，由调用方顺延。"""
        srv = _Srv(("0.0.0.0", p), _Handler)
        srv.token = self.token
        srv.snapshot = self.snapshot
        srv.nodes = self.nodes
        srv.gate = self.gate
        srv.sandbox = self.sandbox
        srv.sess = self.sess
        srv.pi_key = self.pi_key
        srv.owner = self
        return srv

    def start(self):
        last = None
        for p in range(self.want_port, self.want_port + 12):
            try:
                srv = self._bind(p)
            except OSError as e:
                last = e
                continue
            self._srv = srv
            self.port = p
            self._th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2},
                                        name="phone-view", daemon=True)
            self._th.start()
            self._start_watchdog()
            return "http://%s:%d/?k=%s" % (lan_ip(), p, self.token)
        raise last or OSError("no free port")

    # ---- V1.66.74 探活 / 自愈 -------------------------------------------------
    def probe(self, timeout=1.2):
        """真连一次本机端口：进程活着不等于在听，这里量的是「能不能连上」。"""
        p = int(self.port or 0)
        ok = False
        if p:
            try:
                sk = socket.create_connection(("127.0.0.1", p), timeout=timeout)
                sk.close()
                ok = True
            except Exception:                     # noqa: BLE001
                ok = False
        return {"port": p, "listening": ok, "srv": self._srv is not None,
                "heals": self.heals, "down": self.down_count, "last_ok": self.last_ok}

    def _wlog(self, msg):
        try:
            base = os.path.join(os.environ.get("APPDATA", ""), "AihuNode")
            if not os.path.isdir(base):
                os.makedirs(base, exist_ok=True)
            with open(os.path.join(base, "phone_watchdog.log"), "a", encoding="utf-8") as f:
                f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        except Exception:                         # noqa: BLE001
            pass

    def _start_watchdog(self):
        if self._wd_th is not None and self._wd_th.is_alive():
            return
        self._wd_stop = False
        self._wd_th = threading.Thread(target=self._watch, name="phone-watch", daemon=True)
        self._wd_th.start()

    def _watch(self):
        miss = 0
        while not self._wd_stop:
            time.sleep(20)
            if self._wd_stop or self._srv is None:
                break
            if self.probe()["listening"]:
                miss = 0
                self.down_count = 0
                self.last_ok = time.time()
                continue
            miss += 1
            self.down_count = miss
            self._wlog("探活失败第 %d 次（端口 %s）" % (miss, self.port))
            if miss >= 2:
                miss = 0
                self._heal()

    def _heal(self):
        """原地重建监听：先试原端口，占了就从 want_port 往后顺延。"""
        old, self._srv = self._srv, None
        if old is not None:
            try:
                old.server_close()
            except Exception:                     # noqa: BLE001
                pass
        want = self.port or self.want_port
        order = [want] + [x for x in range(self.want_port, self.want_port + 12) if x != want]
        for p in order:
            try:
                srv = self._bind(p)
            except OSError:
                continue
            self._srv = srv
            prev, self.port = self.port, p
            self._th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2},
                                        name="phone-view", daemon=True)
            self._th.start()
            self.heals += 1
            self.down_count = 0
            self._wlog("已重新监听：%s -> %s（第 %d 次自愈）" % (prev, p, self.heals))
            return True
        self._wlog("重新监听失败：%s 起 12 个端口都建不起来" % self.want_port)
        return False

    def stop(self):
        self._wd_stop = True
        srv, self._srv = self._srv, None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        th, self._th = self._th, None
        if th is not None:
            try:
                th.join(timeout=1.5)
            except Exception:  # noqa: BLE001
                pass
