# -*- coding: utf-8 -*-
"""build_release.py —— 生成"干净通用版"发布包（不含任何本机私有数据）

用法：双击或用 python 运行。输出：
  C:\\PiNodeDev\\release\\stage\\AihuNode_爱护节点_V1.66\\        （可直接运行的自检目录）
  E:\\AihuNode通用版\\AihuNode_爱护节点_V1.66_通用版_YYYYMMDD.zip
  E:\\AihuNode通用版\\SHA256_YYYYMMDD.txt
"""
import os, sys, shutil, zipfile, hashlib, datetime, json

VER = "V1.66.97"   # 定稿版：与 main.py 的 APP_VER_PUBLIC、version.txt 必须一致


def _pick_src():
    """自动挑最新的 dist_v* 目录（以前写死 dist_v147，出过一次包拿旧二进制的坑）。"""
    cands = []
    for d in os.listdir(r"C:\PiNodeDev"):
        p = os.path.join(r"C:\PiNodeDev", d, "AihuNode")
        if d.startswith("dist_v") and os.path.isdir(p):
            exe = os.path.join(p, "AihuNode.exe")
            if os.path.isfile(exe):
                cands.append((os.path.getmtime(exe), p, exe))
    if not cands:
        return r"C:\PiNodeDev\dist_v147\AihuNode"
    return sorted(cands)[-1][1]


SRC = _pick_src()
print("源二进制目录:", SRC)
REL = r"C:\PiNodeDev\release"
STAGE = os.path.join(REL, "stage", "AihuNode_爱护节点_%s" % VER)
USB = r"D:\AihuNode存档\03_发布包"     # 2026-12-21 起改为本机 D 盘（U 盘常年不在，之前每次崩在 E:\ 这一步）
USB_COPY = r"D:\AihuNode通用版"
TODAY = datetime.datetime.now().strftime("%Y%m%d")

# 只带这些（白名单）
WHITELIST_DIRS = ["_internal", "LICENSES"]
WHITELIST_FILES = ["AihuNode.exe", "pi_daily.ps1"]
EXTRA_DOCS = [
    (r"文档\Pi超级节点技术要求_守护神_中英对照_v1.0.md", r"文档\技术标准\Pi超级节点技术要求_中英对照.md"),
    (r"文档\Pi节点单机部署技术标准_v1.0_中英对照.md", r"文档\技术标准\Pi节点单机部署技术标准_中英对照.md"),
    (r"文档\Pi节点单机部署技术标准_v1.0.md", r"文档\技术标准\Pi节点单机部署技术标准.md"),
    (r"文档\Pi最低技术要求_守护神_中英对照_v1.0.md", r"文档\技术标准\Pi最低技术要求_中英对照.md"),
    (r"文档\软著与合规\05_最终用户许可协议EULA.docx", r"文档\EULA_最终用户许可协议.docx"),
    (r"文档\软著与合规\04_隐私政策_中英.docx", r"文档\隐私政策_中英.docx"),
]

# 绝不允许出现在包里的东西（校验用）
FORBIDDEN = [
    "settings.json", "guardian_stats.json", "_guard.log", "_crash.log",
    "chain_daily.json", "chain_daily_mainnet.json", "chain_daily_testnet2.json",
    "chain_ops_seen.txt", "last_state.json", "nodes_cache.json",
    "uptime_history.json", "cloud_ips.json", "统计接收地址与口令.txt",
    "wg", "软著与合规", "statistics_key.txt",
]

README = """AihuNode · 通用版 {ver}
================================

这是一个"绿色免安装"程序：整个文件夹复制到任何 Windows 电脑，双击 AihuNode.exe 就能用。
不需要安装，不写系统目录，卸载 = 直接删掉文件夹。

第一次运行（最快的一条路）
--------------------------
0. 右键「一键安装.ps1」→「使用 PowerShell 运行」：它会先自检 64 位/内存/Docker/WSL，
   再结束残留进程、建桌面快捷方式、启动程序，并把节点容器的启动时间记进「安装记录_*.txt」。
   前置条件不满足时它会直接告诉缺什么，不会装个半成品。
1. 也可以直接双击 AihuNode.exe（会请求管理员权限，必须同意，因为要操作节点端口/防火墙）。
2. 屏幕上会先弹出「使用声明与许可条款」窗口：读完点"同意"才会进入主界面。
   （不点同意，界面就一直停在那个小窗口上，不是卡死。）
3. 如果 Windows 弹"Windows 已保护你的电脑 / 未知发布者"：点"更多信息" → "仍要运行"。
   这是没有购买代码签名证书的正常提示，不是病毒。
4. 首次运行会自己生成 guardian_stats.json / settings.json（本机配置），并生成一个随机的匿名安装号。

界面左侧「通用部署 · 小白操作」五步
----------------------------------
① 一键装环境   ② 一键自检自修   ③ 一键配通道   ④ 技术整改意见   ⑤ 新手向导
按 ①②③ 顺序点即可；跑完看"节点健康"分数。

通道归属（设置里可改，默认"托管"）
------------------------------------
- 托管：专网通道由本软件建立，隧道项按本软件建立的接口判。
- 旁路：这台机器上已有别人建的隧道在跑（朋友机器、已有部署），本软件只读检测，
  隧道项改成判"通不通"（接口在跑，或已同步且出站≥8），不因归属扣分；
  自检与修复一律只读，不改 hosts / compose / 容器，匿名统计默认关闭。
- 直连：不用隧道，节点走公网。

关于匿名统计（默认关闭）
------------------------
- 程序自带"绿色统计通道"：默认【不同意、也不发任何请求】。
- 你可以在面板里自己决定是否开启；开启后每次启动静默上报一次，内容只有：
  匿名安装号前 8 位、版本号、系统主版本、启动次数、在线小时、是否同步成功、活跃日期。
- 绝不上传：机器名、用户名、IP、MAC、微信、手机号、钱包、私钥、日志、链数据、目录结构。
- 包里预置了接收地址（api.aihunode.com），但"同意开关"默认是关的，不点就永远不会发。
- 不想联网也可以完全不管它，用「生成回执」离线汇总即可。

注意
----
- 同一个 Pi 账号，不要在两台电脑上同时跑 Testnet2 节点容器，容易触发官方异常判定。
- 本程序不含任何第三方账号、密钥或代理配置，通道（WireGuard / 服务器）请用你自己的。
- 程序本体依赖 Docker Desktop（跑节点容器时）；只做体检/看数据可以不装。

版本文件：AihuNode.exe（{ver}）
许可：见 文档\\EULA_最终用户许可协议.docx；第三方许可见 LICENSES\\
"""


def log(*a):
    print(*a, flush=True)


def main():
    if not os.path.isdir(SRC):
        log("找不到源目录:", SRC); return 1
    # 1. 准备空舞台
    if os.path.isdir(STAGE):
        shutil.rmtree(STAGE)
    os.makedirs(STAGE, exist_ok=True)

    # 2. 白名单复制
    for f in WHITELIST_FILES:
        s = os.path.join(SRC, f)
        if os.path.exists(s):
            shutil.copy2(s, os.path.join(STAGE, f))
            log("copy file:", f)
        else:
            log("!! 缺失:", f)
    for d in WHITELIST_DIRS:
        s = os.path.join(SRC, d)
        if os.path.isdir(s):
            shutil.copytree(s, os.path.join(STAGE, d))
            log("copy dir:", d)

    # 3. 附带公开文档（文档源在源码目录，不在打包产物目录）
    for rel_src, rel_dst in EXTRA_DOCS:
        s = os.path.join(r"C:\PiNodeDev", rel_src)
        if not os.path.exists(s):
            log("!! 缺文档:", rel_src); continue
        t = os.path.join(STAGE, rel_dst)
        os.makedirs(os.path.dirname(t), exist_ok=True)
        shutil.copy2(s, t)
        log("copy doc:", rel_dst)

    # 4. README + 统计配置模板（无 install_id，程序会自己生成）
    with open(os.path.join(STAGE, "README_使用说明.txt"), "w", encoding="utf-8-sig") as f:
        f.write(README.format(ver=VER))
    # 4b. 一键安装脚本（V1.66.31）：前置自检 + 快捷方式 + 启动 + 基线采样
    _inst = os.path.join(r"C:\PiNodeDev", "install", "一键安装.ps1")
    if os.path.exists(_inst):
        shutil.copy2(_inst, os.path.join(STAGE, "一键安装.ps1"))
        log("copy installer: 一键安装.ps1")
    else:
        log("!! 缺一键安装脚本:", _inst)
    with open(os.path.join(STAGE, "guardian_stats.json"), "w", encoding="utf-8") as f:
        json.dump({"install_id": "", "consent": False,
                   "endpoint": "https://api.aihunode.com/", "days": []},
                  f, ensure_ascii=False, indent=1)

    # 5. 安全校验：不能有任何私有文件
    bad = []
    for root, dirs, files in os.walk(STAGE):
        # _internal 是程序内置资源（含一份公开链上示例数据），不算用户数据
        in_internal = os.path.relpath(root, STAGE).split(os.sep)[0] == "_internal"
        for name in files + dirs:
            if name in FORBIDDEN and not in_internal and not (name == "guardian_stats.json" and root == STAGE):
                bad.append(os.path.join(root, name))
    if bad:
        log("!! 检出禁止项，已中止：")
        for b in bad:
            log("   ", b)
        return 2

    # 5b. 文本内容扫描：不得含口令 / 服务器地址 / 邮箱
    SECRETS = ["ahunode-05f32c6bc47f", "ahunode-c95655d851c7",
               "43.160.249.24", "1361590645@qq.com", "qqAazz"]
    hits = []
    for root, _dirs, files in os.walk(STAGE):
        for name in files:
            if os.path.splitext(name)[1].lower() not in (".json", ".txt", ".md", ".ini", ".conf", ".log", ".yml", ".yaml"):
                continue
            p = os.path.join(root, name)
            try:
                txt = open(p, encoding="utf-8", errors="ignore").read()
            except Exception:
                continue
            for s in SECRETS:
                if s in txt:
                    hits.append((p, s))
    if hits:
        log("!! 检出敏感内容，已中止：")
        for p, s in hits:
            log("   ", p, "->", s[:6] + "***")
        return 3

    # 5c. 隐私自检（V1.66.38）：通用版不得含任何私人 IP / UUID / 口令
    #     源码里注释、docstring、界面文案中的地址会随 .pyc 进 exe，肉眼看不见，
    #     所以这里在打包前对源码、打包后对 stage 各扫一遍，命中就中止。
    try:
        import check_privacy
        _privacy_bad = []
        for _f, _h in check_privacy.scan_sources(os.path.dirname(os.path.abspath(__file__))):
            _privacy_bad.append(("源码", _f, _h))
        for _f, _h in check_privacy.scan_stage(STAGE):
            _privacy_bad.append(("产物", _f, _h))
        if _privacy_bad:
            log("!! 隐私自检未通过，已中止（通用版不能带私人信息）：")
            for _src, _f, _h in _privacy_bad:
                log("   [%s]" % _src, _f, "->", _h)
            return 4
        log("隐私自检通过：无私人 IP / UUID / 口令（源码 + 产物两遍）")
    except Exception as e:  # noqa: BLE001
        log("!! 隐私自检无法执行，已中止：", repr(e))
        return 5

    log("安全校验通过：无 settings/wg/口令/日志/账本，无服务器地址与邮箱")

    # 6. 打 zip 到 U 盘
    os.makedirs(USB, exist_ok=True)
    zpath = os.path.join(USB, "AihuNode_爱护节点_%s_通用版_%s.zip" % (VER, TODAY))
    if os.path.exists(zpath):
        os.remove(zpath)
    n = 0
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(STAGE):
            for name in files:
                p = os.path.join(root, name)
                arc = os.path.join("AihuNode_爱护节点_%s" % VER, os.path.relpath(p, STAGE))
                z.write(p, arc)
                n += 1
    size = os.path.getsize(zpath) / 1024.0 / 1024.0
    log("打包完成: %s (%d 个文件, %.1f MB)" % (zpath, n, size))

    # 7. SHA256
    h = hashlib.sha256()
    with open(zpath, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    sha = h.hexdigest()
    spath = os.path.join(USB, "SHA256_%s.txt" % TODAY)
    # V1.66.89：同日重打包会留下同名包的两行不同哈希（谁看都对不上），
    # 所以写入前先按文件名去掉旧行，只保留本条最新记录；不同版本仍各自留档。
    _name = os.path.basename(zpath)
    _keep = []
    if os.path.isfile(spath):
        with open(spath, "r", encoding="utf-8", errors="ignore") as f:
            for _ln in f:
                if (_ln.strip().split("  ")[-1].strip() == _name):
                    continue          # 同名旧行丢弃
                if _ln.strip():
                    _keep.append(_ln.rstrip("\n"))
    _keep.append("%s  %s" % (sha, _name))
    with open(spath, "w", encoding="utf-8") as f:
        f.write("\n".join(_keep) + "\n")
    log("SHA256:", sha)
    log("清单:", spath)
    log("\n自检目录（可直接双击运行）:", STAGE)
    return 0


if __name__ == "__main__":
    sys.exit(main())


