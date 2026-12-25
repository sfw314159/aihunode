# AihuNode 爱护节点

Pi Network 节点的桌面守护工具 + 手机看板。名字取「爱护」二字：装好一台节点，它自己会看着自己。

官网：https://aihunode.com

## 它做什么

- **本机体检**：CPU / 内存 / 磁盘 / 系统版本逐项检查，给一个健康分，并说明扣分依据
- **云部署**：把节点端口映射到自己的云服务器，公网可访问，掉线自动重连
- **掉线自愈**：隧道守护内建在程序里，断线后按计划任务自动拉起，不需要人盯着
- **手机看板**：手机浏览器打开固定域名就能看同一套数据，支持多台节点切换
- **Pi 扫码登录**：用 Pi 账号授权，一次登录长期有效（凭证本机加密保存）
- **中英双语**：界面与日志整套切换，不留半中半英

## 目录结构

```
main.py            主窗口与各功能卡片
core.py            体检、诊断、隧道、云端探测
login_scan.py      Pi 扫码登录（KV 通道）
phoneview.py       手机看板服务
ui_v137.py         版式与自适应布局
i18n.py           中英词表与翻译
powerguard.py      断电守护
tunnelwatch.py     隧道看门狗
standard.py        技术标准分级
site/              手机版网页（豆包造物 + AihuNode Phone）
worker.js          Cloudflare Worker（站点 + 登录页 + 域名验证）
```

## 运行（Windows）

```
py -3.12 -m pip install -r requirements.txt
py -3.12 main.py
```

打包：`py -3.12 -m PyInstaller PiNodeGuardian.spec`

## 状态

V1.66.97（2026-12-25）。开发中，功能与界面仍在调整。

## 著作权

著作权人：王书富（网名：王晟阳）。详见 LICENSE。
