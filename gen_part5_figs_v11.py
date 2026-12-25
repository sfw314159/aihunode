# -*- coding: utf-8 -*-
"""《豆包造物》第五部分配图 v1.1：图 5-1 九件事全景（3×3 三线九件）"""
import os
from PIL import Image, ImageDraw, ImageFont

OUT = r'D:\U盘抢救_20261220\书稿手册\02_截图\第五部分'
os.makedirs(OUT, exist_ok=True)

GREEN = (0x3C, 0xE6, 0x9B)
INK = (0x2E, 0x1B, 0x4F)
GRAY = (0x6B, 0x6B, 0x7B)
LIGHT = (0xF7, 0xFA, 0xF9)
AMBER = (0xF2, 0xA6, 0x3A)
BLUE = (0x3B, 0x82, 0xF6)
W, H = 1800, 1180


def font(size, bold=False):
    p = r'C:\Windows\Fonts\msyhbd.ttc' if bold else r'C:\Windows\Fonts\msyh.ttc'
    return ImageFont.truetype(p, size)


def text_size(d, s, f):
    b = d.textbbox((0, 0), s, font=f)
    return b[2] - b[0], b[3] - b[1]


def center_text(d, cx, cy, s, f, color):
    w, h = text_size(d, s, f)
    d.text((cx - w / 2, cy - h / 2 - 2), s, font=f, fill=color)


def box(d, x, y, w, h, title, sub, color, fill=LIGHT):
    d.rounded_rectangle([x, y, x + w, y + h], radius=18, fill=fill, outline=color, width=3)
    d.text((x + 28, y + 26), title, font=font(34, True), fill=color)
    d.text((x + 28, y + 80), sub, font=font(23), fill=GRAY)


im = Image.new('RGB', (W, H), 'white')
d = ImageDraw.Draw(im)
d.rectangle([0, 0, W, 10], fill=GREEN)
center_text(d, W / 2, 66, '九件事，三条线：跑起来 → 证明归属 → 让人看见', font(50, True), INK)
center_text(d, W / 2, 126, '技术线“跑得起来”，资产线“说得清是我的”，曝光线“看得见、进得去”', font(27), GRAY)
d.line([90, 180, 1710, 180], fill=(0xE2, 0xE6, 0xEA), width=2)

COL = [(90, 560, BLUE, '技术线：先跑起来'),
       (640, 560, GREEN, '资产线：再证明它是我的'),
       (1190, 560, AMBER, '曝光线：最后让人看见')]
for x, w, c, t in COL:
    center_text(d, x + w / 2, 214, t, font(29, True), c)

ITEMS = [
    # 技术线
    (0, 0, '① 上云', '云主机 / 家里的机器', BLUE),
    (0, 1, '② 域名与备案', '域名 → 实名 → 解析 → ICP', BLUE),
    (0, 2, '③ 大模型接入', '开通方舟 → 拿 Key → 填进软件', BLUE),
    # 资产线
    (1, 0, '④ 软件著作权', '源程序 60 页 + 说明书', GREEN),
    (1, 1, '⑤ 商标', '第 9 / 42 / 35 类', GREEN),
    (1, 2, '⑥ 专利', '方法 + 系统 + 存储介质', GREEN),
    # 曝光线
    (2, 0, '⑦ 黑客松参赛', '三分钟视频 → 按赛程提交', AMBER),
    (2, 1, '⑧ 上架 Pi 生态', '官方九步 → 进生态目录', AMBER),
    (2, 2, '⑨ 工具引索', '入口 → 路径 → 按钮', AMBER),
]
BH, GAP = 150, 26
for col, row, title, sub, color in ITEMS:
    x = COL[col][0] + 12
    y = 290 + row * (BH + GAP)
    box(d, x, y, 536, BH, title, sub, color)

# 连接箭头（同一列内向下）
for col in (0, 1, 2):
    xc = COL[col][0] + 12 + 268
    for row in (0, 1):
        y1 = 290 + row * (BH + GAP) + BH
        d.line([xc, y1 + 2, xc, y1 + GAP - 6], fill=(0xC8, 0xD2, 0xCE), width=3)
        d.polygon([(xc, y1 + GAP - 2), (xc - 6, y1 + GAP - 12), (xc + 6, y1 + GAP - 12)], fill=(0xC8, 0xD2, 0xCE))

d.rounded_rectangle([90, 830, 1710, 1120], radius=18, fill=(0xFF, 0xFB, 0xF0), outline=AMBER, width=3)
d.text((120, 852), '先后关系：九件事不是并列的九个动作，而是有依赖的三组', font=font(28, True), fill=AMBER)
d.text((120, 902), '第一组 ①②③：先有机器、有名字、会说话 —— 这一步做完，作品才算“能跑、能访问、能回答”。', font=font(25), fill=GRAY)
d.text((120, 946), '第二组 ④⑤⑥：先申请著作权（出证最快），商标与专利并行；三件都是“先申请、后公开”。', font=font(25), fill=GRAY)
d.text((120, 990), '第三组 ⑦⑧⑨：比赛拿曝光，上架进生态目录，工具引索保证前八件都能自己走完。', font=font(25), fill=GRAY)
d.text((120, 1046), '硬约束：所有 Key 与口令不落盘、不进截图；Pi 生态内只允许 Pi 计价，支付只认服务端完成的结果。',
       font=font(24, True), fill=(0x8A, 0x5A, 0x00))

im.save(os.path.join(OUT, 'F5-01_九件事全景.png'), dpi=(200, 200))
print('OK ->', os.path.join(OUT, 'F5-01_九件事全景.png'))
