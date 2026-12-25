# -*- coding: utf-8 -*-
"""《豆包造物》第五部分配图：图 5-1 五件事全景与依赖；图 5-2 办理时限对照"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = r'D:\U盘抢救_20261220\书稿手册\02_截图\第五部分'
os.makedirs(OUT, exist_ok=True)

GREEN = (0x3C, 0xE6, 0x9B)
INK = (0x2E, 0x1B, 0x4F)
GRAY = (0x6B, 0x6B, 0x7B)
LIGHT = (0xF4, 0xF7, 0xF6)
AMBER = (0xF2, 0xA6, 0x3A)
BLUE = (0x3B, 0x82, 0xF6)
W, H = 1800, 1000


def font(size, bold=False):
    p = r'C:\Windows\Fonts\msyhbd.ttc' if bold else r'C:\Windows\Fonts\msyh.ttc'
    return ImageFont.truetype(p, size)


def canvas(h=H):
    im = Image.new('RGB', (W, h), 'white')
    return im, ImageDraw.Draw(im)


def text_size(d, s, f):
    b = d.textbbox((0, 0), s, font=f)
    return b[2] - b[0], b[3] - b[1]


def center_text(d, cx, cy, s, f, color):
    w, h = text_size(d, s, f)
    d.text((cx - w / 2, cy - h / 2 - 2), s, font=f, fill=color)


def box(d, x, y, w, h, title, sub, color, fill=LIGHT, tf=None, sf=None):
    d.rounded_rectangle([x, y, x + w, y + h], radius=18, fill=fill, outline=color, width=3)
    tf = tf or font(34, True)
    sf = sf or font(24)
    center_text(d, x + w / 2, y + h * 0.36, title, tf, color)
    if sub:
        center_text(d, x + w / 2, y + h * 0.72, sub, sf, GRAY)


# ---------------- 图 5-1 ----------------
im, d = canvas(1160)
d.rectangle([0, 0, W, 8], fill=GREEN)
center_text(d, W / 2, 70, '从一行代码，到一份能主张权利的资产', font(52, True), INK)
center_text(d, W / 2, 128, '八件事，三条线：技术线“跑得起来”，资产线“说得清是我的”，曝光线“让人看见”', font(28), GRAY)

d.line([90, 210, 1710, 210], fill=(0xE2, 0xE6, 0xEA), width=2)
center_text(d, 250, 250, '技术线：先跑起来', font(28, True), BLUE)

# 4 个盒子一行
BQ = [(60, 400), (455), (850), (1245)]
box(d, 60, 290, 400, 150, '① 上云', '云主机 / 家里的机器', BLUE)
box(d, 500, 290, 400, 150, '② 域名', '注册 → 实名 → 解析', BLUE)
box(d, 940, 290, 400, 150, '③ 备案与合规', 'ICP 备案 / 隐私政策', BLUE, AMBER)
box(d, 1380, 290, 400, 150, '④ 大模型接入', '开通方舟 → 拿 Key → 填进软件', BLUE)
for x in (460, 900, 1340):
    d.line([x, 365, x + 40, 365], fill=GRAY, width=3)
    d.polygon([(x + 40, 365), (x + 26, 357), (x + 26, 373)], fill=GRAY)

d.line([90, 480, 1710, 480], fill=(0xE2, 0xE6, 0xEA), width=2)
center_text(d, 330, 520, '资产线：再证明它是我的', font(28, True), GREEN)

box(d, 150, 560, 460, 150, '⑤ 著作权（软著）', '源程序 60 页 + 说明书', GREEN)
box(d, 670, 560, 460, 150, '⑥ 商标', '第 9 / 42 / 35 类', GREEN)
box(d, 1190, 560, 460, 150, '⑦ 专利', '方法 + 系统 + 存储介质', GREEN)
for x in (610, 1130):
    d.line([x, 635, x + 60, 635], fill=GRAY, width=3)
    d.polygon([(x + 60, 635), (x + 46, 627), (x + 46, 643)], fill=GRAY)

d.rounded_rectangle([90, 760, 1710, 1000], radius=18, fill=(0xFF, 0xFB, 0xF0), outline=AMBER, width=3)
d.text((120, 782), '曝光线：让人看见', font=font(28, True), fill=AMBER)
box(d, 150, 830, 470, 130, '⑧ 黑客松参赛', '作品视频 → 报名 → 按时区提交', AMBER)
d.text((680, 848), '把前两线的成果，变成一份“可被评价的作品”', font=font(30, True), fill=INK)
d.text((680, 900), '硬要求：三分钟视频、公开可访问链接、仓库或镜像地址；截止时间按主办方时区换算', font=font(25), fill=GRAY)
d.text((680, 942), '顺序：先上云、域名、大模型接入（能跑能答）→ 软著（权属凭证最快）→ 商标专利并行', font=font(25), fill=GRAY)
im.save(os.path.join(OUT, 'F5-01_八件事全景.png'), dpi=(200, 200))

# ---------------- 图 5-2 ----------------
im, d = canvas(940)
d.rectangle([0, 0, W, 8], fill=GREEN)
center_text(d, W / 2, 60, '各件办下来要多久（单位：月，含常规排队）', font(46, True), INK)
center_text(d, W / 2, 112, '横轴 0–36 个月；条形为常规时长区间，实际以官方受理进度为准', font(26), GRAY)

LEFT = 300
RIGHT = 1690
TOP = 175
ROWH = 132
rows = [
    ('域名注册与实名', 0.1, 0.5, BLUE, '当天—2 周'),
    ('大模型接入（实名＋开通）', 0.2, 1.0, BLUE, '当天—1 周'),
    ('ICP 备案', 0.5, 1.2, BLUE, '2—4 周'),
    ('软著（常规）', 1.0, 3.5, GREEN, '1—3 个月'),
    ('软著（加急）', 0.5, 1.2, GREEN, '3—5 个工作日'),
    ('商标（从申请到注册）', 1.0, 12.0, AMBER, '9—12 个月'),
    ('实用新型专利', 1.0, 10.0, AMBER, '6—10 个月'),
    ('发明专利', 1.0, 30.0, AMBER, '2—3 年'),
]
MAXM = 36


def x_of(m):
    return LEFT + (RIGHT - LEFT) * m / MAXM


for i in range(0, MAXM + 1, 6):
    x = x_of(i)
    d.line([x, TOP - 12, x, TOP + ROWH * len(rows) - 10], fill=(0xE8, 0xEA, 0xEE), width=1)
    center_text(d, x, TOP - 34, str(i), font(22), GRAY)

for idx, (name, s, e, color, label) in enumerate(rows):
    y = TOP + idx * ROWH
    center_text(d, LEFT - 20, y + 30, name, font(25), INK) if False else None
    w, h = text_size(d, name, font(25))
    d.text((LEFT - 24 - w, y + 26), name, font=font(25), fill=INK)
    x1, x2 = x_of(s), x_of(e)
    d.rounded_rectangle([x1, y + 10, x2, y + 52], radius=10, fill=color)
    d.text((x2 + 14, y + 20), label, font=font(23), fill=GRAY)

d.rounded_rectangle([90, 820, 1710, 900], radius=16, fill=LIGHT, outline=(0xD8, 0xDE, 0xD8), width=2)
center_text(d, W / 2, 860, '结论：软著最快出证、商标最需要提前、发明专利最需要耐心——三件事的启动时间不该一样',
            font(27, True), GRAY)
im.save(os.path.join(OUT, 'F5-02_办理时限.png'), dpi=(200, 200))

print('OK 图两张 ->', OUT)

