# -*- coding: utf-8 -*-
r"""usb_archive.py —— 把"每一版的运行原始数据"先存到 U 盘，之后才允许删运行目录。

为什么要这个脚本：
  换版、清机、重装之前，安装目录里的 _guard.log、体检明细、设置、手机看板日志、
  以及 %APPDATA%\AihuNode 下的 health_last.txt / peer_storm.jsonl 都是"原始数据"，
  一旦删掉就再也回不来。规则固定为：**先归档到 U 盘，再删**。

用法：
    python usb_archive.py                归档当前存在所有 C:\AihuNode_* 安装目录 + APPDATA 数据
    python usb_archive.py --dir <路径>   只归档指定目录
    python usb_archive.py --list         只列出会归档什么，不复制

产出：
    <U盘>\AihuNode存档\05_运行数据\<版本>_<时间戳>.zip
    <U盘>\AihuNode存档\05_运行数据\归档记录.md
"""
import datetime
import os
import shutil
import sys
import zipfile

ARCH = "AihuNode存档"
SUB = "05_运行数据"

# 只收这些后缀的运行数据（不收 exe / _internal / 镜像 / 数据库卷）
DATA_EXT = (".log", ".txt", ".json", ".ini", ".cfg", ".csv", ".md", ".lnk", ".bat", ".ps1", ".yaml", ".yml")
DATA_NAME = ("_guard.log", "peer_storm.jsonl", "health_last.txt", "settings.json",
             "version.txt", "CHANGELOG.md")


def find_usb():
    for d in "EFGHIJKLMNOPQRSTUVWXYZ":
        p = "%s:\\" % d
        try:
            if os.path.isdir(p) and os.path.exists(os.path.join(p, ARCH)):
                return p
        except OSError:
            continue
    return None


def usb_root():
    u = find_usb()
    if not u:
        return None
    return os.path.join(u, ARCH, SUB)


def collect(src, out_list, rel=""):
    """挑出运行数据文件（跳过 _internal / exe / 缓存目录）。"""
    skip = {"_internal", "__pycache__", "dist", "build", "node_modules"}
    try:
        for name in sorted(os.listdir(src)):
            p = os.path.join(src, name)
            r = os.path.join(rel, name) if rel else name
            if os.path.isdir(p):
                if name in skip:
                    continue
                collect(p, out_list, r)
            else:
                if name.lower().endswith(DATA_EXT) or name in DATA_NAME:
                    out_list.append((p, r))
    except OSError:
        pass


def ver_of(path):
    base = os.path.basename(path.rstrip("\\/"))
    return base or "unknown"


def archive_one(src, out_dir, tag=None, dry=False):
    files = []
    collect(src, files)
    if not files:
        print("  跳过（没有运行数据）:", src)
        return None
    ver = tag or ver_of(src)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    name = "%s_%s.zip" % (ver, ts)
    dst = os.path.join(out_dir, name)
    print("  %s -> %s (%d 个文件)" % (src, name, len(files)))
    if dry:
        return dst
    os.makedirs(out_dir, exist_ok=True)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for p, r in files:
            try:
                z.write(p, r)
            except OSError:
                pass
    return dst


def main(argv):
    dry = "--list" in argv
    root = usb_root()
    if not root:
        print("没找到 U 盘（缺 <盘>:\\%s 目录），本次不归档。" % ARCH)
        return 1
    print("归档目标:", root)

    targets = []
    if "--dir" in argv:
        i = argv.index("--dir")
        if i + 1 < len(argv):
            targets = [argv[i + 1]]
    if not targets:
        for d in "CDEFGH":
            base = "%s:\\" % d
            if not os.path.isdir(base):
                continue
            for name in os.listdir(base):
                p = os.path.join(base, name)
                if os.path.isdir(p) and name.startswith("AihuNode_") and "爱护节点" not in name:
                    targets.append(p)
                elif os.path.isdir(p) and name.startswith("AihuNode_") and "爱护节点" in name:
                    targets.append(p)

    made = []
    for t in targets:
        try:
            r = archive_one(t, root, dry=dry)
            if r:
                made.append(r)
        except Exception as e:  # noqa: BLE001
            print("  失败:", t, str(e)[:80])

    # APPDATA 里的运行数据（所有版本共用一份）
    appdata = os.path.join(os.environ.get("APPDATA", ""), "AihuNode")
    if os.path.isdir(appdata):
        try:
            r = archive_one(appdata, root, tag="APPDATA", dry=dry)
            if r:
                made.append(r)
        except Exception as e:  # noqa: BLE001
            print("  失败:", appdata, str(e)[:80])

    if made and not dry:
        rec = os.path.join(root, "归档记录.md")
        new = not os.path.exists(rec)
        with open(rec, "a", encoding="utf-8") as f:
            if new:
                f.write("# 运行数据归档记录\n\n| 时间 | 归档包 |\n|---|---|\n")
            for m in made:
                f.write("| %s | %s |\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                           os.path.basename(m)))
        print("共归档 %d 个包，记录已写入 %s" % (len(made), rec))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
