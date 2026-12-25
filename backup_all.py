# -*- coding: utf-8 -*-
"""backup_all.py —— 一键把"原始资料 + 当前成品"归档到 U 盘，永不覆盖旧版本

目录结构（U 盘）：
  E:\\AihuNode存档\\
      01_源码\\         PiNodeDev_<版本>_<日期时间>.zip        源码+素材+文档脚本（不含 build/dist/缓存）
      02_成品\\         守护神_<版本>_<日期时间>.zip            成品目录全量（含 settings/文档/配置）
      03_发布包\\       通用版 zip（build_release.py 的产物）
      04_文档\\         文档_<日期时间>.zip                      纯文档目录（便于直接翻看）
      MANIFEST.txt      每次归档追加一行：时间/版本/文件/大小/SHA256

原则：只新增，不删除、不覆盖。同名冲突时自动加时间戳。
"""
import os, sys, re, json, zipfile, hashlib, datetime, shutil

DEV = r"C:\PiNodeDev"
APP = r"C:\Pi节点守护神"
REL = r"C:\PiNodeDev\release"
USB = r"E:\AihuNode存档"
EXCLUDE_DIRS = {"build", "__pycache__", ".git", "dist", ".idea", ".vscode", "release"}
EXCLUDE_EXT = {".pyc", ".pyo"}


def ver():
    try:
        s = open(os.path.join(DEV, "main.py"), encoding="utf-8").read()
        m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', s)
        return m.group(1) if m else "unknown"
    except Exception:
        return "unknown"


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1024 * 1024), b""):
            h.update(c)
    return h.hexdigest()


def zip_dir(src, dst, skip_dirs=(), skip_ext=()):
    n = 0
    base = os.path.basename(src.rstrip("\\"))
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for name in files:
                if os.path.splitext(name)[1].lower() in skip_ext:
                    continue
                p = os.path.join(root, name)
                arc = os.path.join(base, os.path.relpath(p, src))
                try:
                    z.write(p, arc)
                    n += 1
                except Exception as e:
                    print("  skip", p, e)
    return n


def unique(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 2
    while os.path.exists("%s_%d%s" % (stem, i, ext)):
        i += 1
    return "%s_%d%s" % (stem, i, ext)


def main():
    V = ver()
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    dirs = {k: os.path.join(USB, k) for k in ("01_源码", "02_成品", "03_发布包", "04_文档")}
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)

    done = []

    # 1) 源码
    p = unique(os.path.join(dirs["01_源码"], "PiNodeDev_%s_%s.zip" % (V, stamp)))
    n = zip_dir(DEV, p, EXCLUDE_DIRS, EXCLUDE_EXT)
    done.append(("源码", p, n))
    print("源码:", p, n, "files")

    # 2) 成品（含本机配置与文档，原始资料完整保留）
    if os.path.isdir(APP):
        p = unique(os.path.join(dirs["02_成品"], "守护神_%s_%s.zip" % (V, stamp)))
        n = zip_dir(APP, p)
        done.append(("成品", p, n))
        print("成品:", p, n, "files")

    # 3) 文档
    doc = os.path.join(APP, "文档")
    if os.path.isdir(doc):
        p = unique(os.path.join(dirs["04_文档"], "文档_%s.zip" % stamp))
        n = zip_dir(doc, p)
        done.append(("文档", p, n))
        print("文档:", p, n, "files")

    # 4) 发布包（把 U 盘上已生成的通用版 zip 归入存档，不删除原文件）
    for src_dir in (r"E:\AihuNode通用版", os.path.join(REL, "stage")):
        if not os.path.isdir(src_dir):
            continue
        for name in os.listdir(src_dir):
            if name.lower().endswith(".zip"):
                s = os.path.join(src_dir, name)
                t = os.path.join(dirs["03_发布包"], name)
                if not os.path.exists(t):
                    shutil.copy2(s, t)
                    done.append(("发布包", t, 0))
                    print("发布包:", t)

    # 5) MANIFEST
    man = os.path.join(USB, "MANIFEST.txt")
    new = not os.path.exists(man)
    with open(man, "a", encoding="utf-8") as f:
        if new:
            f.write("# AihuNode 归档清单（只增不删）\n")
            f.write("# 时间\t版本\t类别\t文件\t大小MB\tSHA256\n")
        for kind, p, n in done:
            if not os.path.exists(p):
                continue
            mb = os.path.getsize(p) / 1024 / 1024
            f.write("%s\t%s\t%s\t%s\t%.1f\t%s\n" %
                    (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), V, kind,
                     os.path.basename(p), mb, sha256(p)))
    print("\n清单:", man)
    print("U 盘剩余: %.1f GB" % (shutil.disk_usage(USB).free / 1024 ** 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
