# -*- coding: utf-8 -*-
"""生成《豆包造物》第 7 章配图（7 张）——纯 PIL 绘制，文字精确、可重跑。
输出：D:\\U盘抢救_20261220\\书稿手册\\02_截图\\第7章
"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = r'D:\U盘抢救_20261220\书稿手册\02_截图\第7章'
os.makedirs(OUT, exist_ok=True)

FONT = r'C:\Windows\Fonts\msyh.ttc'
FONTB = r'C:\Windows\Fonts\msyhbd.ttc'

INK = (46, 27, 79)          # 深紫，与书稿标题色一致
GREEN = (60, 230, 155)      # 木绿，品牌本命色
GREEN_D = (24, 138, 92)
AMBER = (242, 179, 68)
RED = (229, 83, 61)
GREY = (244, 244, 247)
GREY_L = (250, 250, 252)
LINE = (200, 200, 210)
WHITE = (255, 255, 255)

W = 1800


def f(sz, bold=False):
    return ImageFont.truetype(FONTB if bold else FONT, sz)


def canvas(h, bg=WHITE):
    im = Image.new('RGB', (W, h), bg)
    return im, ImageDraw.Draw(im)


def title(d, text, sub=None):
    d.text((80, 50), text, font=f(46, True), fill=INK)
    if sub:
        d.text((80, 116), sub, font=f(26), fill=(110, 110, 125))


def rr(d, box, r, fill, outline=None, width=3):
    d.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def mid(d, box, lines, font, fill=INK, gap=8):
    """在矩形内居中排版多行文字"""
    x0, y0, x1, y1 = box
    heights = [d.textbbox((0, 0), ln, font=font)[3] for ln in lines]
    total = sum(heights) + gap * (len(lines) - 1)
    y = y0 + (y1 - y0 - total) / 2
    for ln, h in zip(lines, heights):
        w = d.textlength(ln, font=font)
        d.text((x0 + (x1 - x0 - w) / 2, y), ln, font=font, fill=fill)
        y += h + gap


def arrow_down(d, x, y0, y1, color=INK, w=4):
    d.line([(x, y0), (x, y1 - 12)], fill=color, width=w)
    d.polygon([(x - 12, y1 - 14), (x + 12, y1 - 14), (x, y1)], fill=color)


def arrow_right(d, y, x0, x1, color=INK, w=4):
    d.line([(x0 + 12, y), (x1, y)], fill=color, width=w)
    d.polygon([(x1 - 2, y - 12), (x1 - 2, y + 12), (x1 + 12, y)], fill=color)


# ---------------------------------------------------------------- 图 7-1 漏斗
def fig1():
    im, d = canvas(1290)
    title(d, '图 7-1　三层漏斗诊断法', '先判“活着吗”，再判“通不通”，最后判“准不准”')
    layers = [
        ('第一层　活着吗', '供电 / 系统 / 进程', 'Kernel-Power 41、容器是否 Running、core 是否 RUNNING', GREEN),
        ('第二层　通不通', '网络 / 端口 / 隧道', '三处端口一致、入站是否 ≥1、隧道是否在线', AMBER),
        ('第三层　准不准', '口径 / 显示 / 统计', 'peer 数从 API 取、健康分分母、缓存值不算数', (120, 170, 235)),
    ]
    top, h, gap = 210, 240, 54
    widths = [1180, 980, 780]
    for i, (t, k, s, c) in enumerate(layers):
        wdt = widths[i]
        x0 = (W - wdt) / 2
        y0 = top + i * (h + gap)
        rr(d, (x0, y0, x0 + wdt, y0 + h), 18, GREY, LINE, 3)
        rr(d, (x0, y0, x0 + 16, y0 + h), 8, c)
        d.text((x0 + 44, y0 + 26), t, font=f(34, True), fill=INK)
        d.text((x0 + 44, y0 + 78), k, font=f(26), fill=c if c != AMBER else (190, 130, 20))
        d.text((x0 + 44, y0 + 130), s, font=f(22), fill=(105, 105, 120))
        if i < len(layers) - 1:
            arrow_down(d, W / 2, y0 + h + 6, y0 + h + gap - 6)
    rr(d, (240, 1080, W - 240, 1210), 14, INK)
    mid(d, (240, 1080, W - 240, 1210), ['判定了层级，才知道该看哪本日志——不要一上来就翻最底层'], f(30, True), WHITE)
    im.save(os.path.join(OUT, 'F7-01_三层漏斗.png'), dpi=(200, 200))


# ---------------------------------------------------------------- 图 7-2 九类全景
def fig2():
    im, d = canvas(960)
    title(d, '图 7-2　九类问题全景', '从“电”到“口径”，一层一层往里走')
    cats = [
        ('F-A', '物理与供电', '断电、死机、来电不自启', RED),
        ('F-B', '系统与服务', '更新重启、时间、编码', AMBER),
        ('F-C', '容器与 Docker', '引擎未起、进程假活', GREEN),
        ('F-D', '节点进程', 'core 崩溃、数据损坏', RED),
        ('F-E', '网络与端口', '入站归零、三处不一致', AMBER),
        ('F-F', '通道与远程', '隧道断、看板打不开', GREEN),
        ('F-G', '账号与门户', '权限、验证、提交规范', (120, 170, 235)),
        ('F-H', '构建与发布', '打包、哈希、部署', (150, 120, 220)),
        ('F-I', '观测与判据', '口径错、日志无日期', (90, 160, 190)),
    ]
    cw, ch, gx, gy = 500, 240, 60, 54
    x0, y0 = 80, 210
    for i, (code, name, desc, c) in enumerate(cats):
        r, col = divmod(i, 3)
        x = x0 + col * (cw + gx)
        y = y0 + r * (ch + gy)
        rr(d, (x, y, x + cw, y + ch), 16, GREY_L, LINE, 2)
        rr(d, (x, y, x + cw, y + 10), 0, c)
        d.text((x + 26, y + 34), code, font=f(30, True), fill=c)
        d.text((x + 110, y + 30), name, font=f(32, True), fill=INK)
        d.text((x + 26, y + 96), desc, font=f(22), fill=(105, 105, 120))
        d.text((x + 26, y + 142), '先查：见 7.%d 诊断顺序' % (i + 1), font=f(20), fill=(150, 150, 165))
    im.save(os.path.join(OUT, 'F7-02_九类全景.png'), dpi=(200, 200))


# ---------------------------------------------------------------- 图 7-3 启机时序
def fig3():
    im, d = canvas(920)
    title(d, '图 7-3　一次真实开机：每一分钟节点在做什么', '2026-12-20 实测，从“按下电源”到“高度追平”')
    ev = [
        ('05:04:18', '开机', '系统启动', GREEN),
        ('05:05:07', '网关容器起', 'Docker 自启正常', GREEN),
        ('05:05:31', '节点容器起', 'postgres＋core 同时拉起', GREEN),
        ('05:05:34', 'core 崩', 'SIGABRT，0.4 秒', RED),
        ('05:05:42', '判 FATAL', '重试 5 次后放弃', RED),
        ('05:09→06:04', '12 次无效重试', '每 5 分钟拉一次，全部秒崩', AMBER),
        ('06:03:19', '抢救', '备份库＋换 buckets', (120, 170, 235)),
        ('06:08:26', 'core 正常', '进程稳定运行', GREEN),
        ('06:10', '高度追平', 'Synced，恢复出块', GREEN),
    ]
    x0, x1, y = 90, W - 90, 470
    d.line([(x0, y), (x1, y)], fill=LINE, width=6)
    step = (x1 - x0) / (len(ev) - 1)
    for i, (t, name, note, c) in enumerate(ev):
        x = x0 + i * step
        d.ellipse([x - 13, y - 13, x + 13, y + 13], fill=c, outline=WHITE, width=3)
        up = (i % 2 == 0)
        ty = y - 190 if up else y + 30
        w = 250
        bx = min(max(x - w / 2, 60), W - 60 - w)
        rr(d, (bx, ty, bx + w, ty + 150), 12, GREY_L, LINE, 2)
        d.text((bx + 16, ty + 14), t, font=f(24, True), fill=c if c != AMBER else (190, 130, 20))
        d.text((bx + 16, ty + 52), name, font=f(26, True), fill=INK)
        for j, seg in enumerate(note.split('\n')):
            d.text((bx + 16, ty + 96 + j * 28), seg, font=f(18), fill=(105, 105, 120))
        d.line([(x, ty + 150 if up else y - 13), (x, y - 16 if up else ty)], fill=LINE, width=2)
    rr(d, (90, 700, W - 90, 850), 14, (253, 240, 238), RED, 3)
    mid(d, (90, 700, W - 90, 850),
        ['看这张图只要记住一件事：前 7 秒就出了结果，后面 58 分钟全是无效重试。',
         '“卡住”不是慢，是有人一直在原地拉一个起不来的进程。'], f(27), (150, 45, 35), 10)
    im.save(os.path.join(OUT, 'F7-03_启机时序.png'), dpi=(200, 200))


# ---------------------------------------------------------------- 图 7-4 处置分级
def fig4():
    im, d = canvas(1420)
    title(d, '图 7-4　core 起不来的分级处置（别跳级）', '每一级都写清了“什么时候进下一级”')
    steps = [
        ('L0', '先看 5 分钟', '开机后什么都不做，Docker 与数据库都要时间', GREEN),
        ('L1', '等自愈动手', '看 autoheal 日志与 evidence 目录，15 分钟为限', GREEN),
        ('L2', '手动拉一次 core', '仍崩：读 evidence 里的 pg_isready 与 stderr', AMBER),
        ('L3', '优雅重启容器', 'docker restart，让数据库干净关闭后重来', AMBER),
        ('L4', '数据层抢救', '备份库 → 停容器 → buckets 留档 → 起容器', RED),
        ('L5', '配置回退', '换过配置才用：还原备份文件再重启', RED),
    ]
    y = 210
    for code, name, note, c in steps:
        rr(d, (110, y, W - 110, y + 150), 14, GREY_L, LINE, 3)
        rr(d, (110, y, 110 + 130, y + 150), 14, c)
        mid(d, (110, y, 240, y + 150), [code], f(46, True), WHITE)
        d.text((270, y + 28), name, font=f(34, True), fill=INK)
        d.text((270, y + 86), note, font=f(24), fill=(105, 105, 120))
        if y < 1000:
            arrow_down(d, 210, y + 156, y + 196, LINE)
        y += 196
    im.save(os.path.join(OUT, 'F7-04_处置分级.png'), dpi=(200, 200))


# ---------------------------------------------------------------- 图 7-5 复盘时间轴
def fig5():
    im, d = canvas(1000)
    title(d, '图 7-5　60 分钟是怎么被浪费掉的', '把这段经历切成四段，一眼就能看出哪一段本来可以避免')
    rows = [
        ('01:09–05:03', '3 小时 54 分', '死机后被闲置等待（Windows 更新在 05:03 触发重启）',
         (200, 200, 210), (95, 95, 110)),
        ('05:04–05:05', '50 秒', '开机到容器起来——这一段完全正常',
         GREEN, WHITE),
        ('05:05–06:03', '58 分钟', 'core 反复崩溃＋12 次无效重试（本可 3 分钟内解决）',
         RED, WHITE),
        ('06:03–06:10', '7 分钟', '数据层抢救 → core 起身 → 高度追平',
         GREEN_D, WHITE),
    ]
    y = 230
    for tr, dur, note, bg, fg in rows:
        d.text((100, y + 22), tr, font=f(24, True), fill=INK)
        rr(d, (390, y, 610, y + 96), 12, bg)
        mid(d, (390, y, 610, y + 96), [dur], f(28, True), fg)
        d.text((650, y + 6), note.split('（')[0], font=f(28, True), fill=INK)
        if '（' in note:
            d.text((650, y + 56), '（' + note.split('（')[1], font=f(21), fill=(120, 120, 135))
        y += 172
    rr(d, (100, 930 - 30, W - 100, 960), 0, WHITE)
    d.text((100, 908), '结论：58 分钟里需要做的只有一次“优雅重启”或一次数据层抢救，其余全是原地空转。',
           font=f(26, True), fill=(150, 45, 35))
    im.save(os.path.join(OUT, 'F7-05_复盘时间轴.png'), dpi=(200, 200))


# ---------------------------------------------------------------- 图 7-6 判据阈值
def fig6():
    im, d = canvas(760)
    title(d, '图 7-7　一条硬判据：出站 ≥8、入站 ≥1', '任一归零，就按 core 中断处理，不要等')
    rows = [
        ('出站连接 out', '12', '判据：≥ 8 视为正常', '归零 = core 已中断', '正常', GREEN_D),
        ('入站连接 in', '4', '判据：≥ 1 视为正常', '波动正常，归零才是异常', '正常', GREEN_D),
    ]
    y = 210
    for name, cur, rule, warn, pill, pc in rows:
        rr(d, (100, y, W - 100, y + 190), 16, GREY_L, LINE, 3)
        d.text((140, y + 26), name, font=f(28, True), fill=INK)
        d.text((140, y + 82), cur, font=f(76, True), fill=pc)
        d.text((300, y + 96), '当前实测', font=f(22), fill=(140, 140, 155))
        d.text((520, y + 48), rule, font=f(26, True), fill=INK)
        d.text((520, y + 104), warn, font=f(24), fill=(120, 120, 135))
        rr(d, (W - 300, y + 60, W - 140, y + 132), 10, pc)
        mid(d, (W - 300, y + 60, W - 140, y + 132), [pill], f(32, True), WHITE)
        y += 220
    d.text((100, y + 30), '注：数字取自节点 API 的 authenticated_peers，界面缓存值不作为判定依据。',
           font=f(22), fill=(140, 140, 155))
    im.save(os.path.join(OUT, 'F7-07_判据阈值.png'), dpi=(200, 200))


# ---------------------------------------------------------------- 图 7-7 三处一致
def fig7():
    im, d = canvas(730)
    title(d, '图 7-6　端口“三处一致”才叫放行', '任何一处漏了，外部都连不进来，但本机看着一切正常')
    boxes = [('Windows 防火墙', '入站规则 31400–31409', GREEN),
             ('路由器 NAT / 端口映射', '内外端口一一对应', AMBER),
             ('云安全组', '入方向放行同段端口', (120, 170, 235))]
    y = 220
    for i, (name, note, c) in enumerate(boxes):
        x = 100 + i * 560
        rr(d, (x, y, x + 500, y + 210), 16, GREY_L, LINE, 3)
        rr(d, (x, y, x + 500, y + 12), 0, c)
        d.text((x + 30, y + 46), name, font=f(32, True), fill=INK)
        d.text((x + 30, y + 108), note, font=f(24), fill=(105, 105, 120))
        d.text((x + 30, y + 152), '对外拨测：telnet 公网IP 31401', font=f(20), fill=(150, 150, 165))
        if i < 2:
            arrow_right(d, y + 105, x + 505, x + 552, LINE)
    rr(d, (100, 520, W - 100, 660), 14, INK)
    mid(d, (100, 520, W - 100, 660),
        ['判定只看一处：从外网拨测端口通不通。',
         '本机 10/10 显示 open，不等于外面能进来。'], f(28, True), WHITE, 12)
    im.save(os.path.join(OUT, 'F7-06_端口三处一致.png'), dpi=(200, 200))


if __name__ == '__main__':
    fig1(); fig2(); fig3(); fig4(); fig5(); fig6(); fig7()
    for n in sorted(os.listdir(OUT)):
        print(n, os.path.getsize(os.path.join(OUT, n)))
