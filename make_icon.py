# -*- coding: utf-8 -*-
"""几何精确绘制「Pi 节点安全卫士」图标：左右严格对称，四顶点共圆。"""
from PIL import Image, ImageDraw, ImageFont
import glob

S = 2048
K = S / 2.0 / 0.95
CX = CY = S / 2.0

def P(x, y): return (CX + x * K, CY + y * K)

A = (-0.720, -0.617); B = (0.720, -0.617)
C = (-0.940, 0.020); D = (0.940, 0.020); E = (0.0, 0.950)

def quad(p0, p1, p2, n=160):
    return [((1-(i/n))**2*p0[0] + 2*(1-i/n)*(i/n)*p1[0] + (i/n)**2*p2[0],
             (1-(i/n))**2*p0[1] + 2*(1-i/n)*(i/n)*p1[1] + (i/n)**2*p2[1])
            for i in range(n+1)]

def chaikin(pts, it=2):
    for _ in range(it):
        out = []
        n = len(pts)
        for i in range(n):
            p, q = pts[i], pts[(i+1) % n]
            out.append((0.75*p[0]+0.25*q[0], 0.75*p[1]+0.25*q[1]))
            out.append((0.25*p[0]+0.75*q[0], 0.25*p[1]+0.75*q[1]))
        pts = out
    return pts

base  = quad(A, (0.0, -0.700), B) + quad(B, (0.950, -0.330), D)
base += quad(D, (0.600, 0.560), E) + quad(E, (-0.600, 0.560), C)
base += quad(C, (-0.950, -0.330), A)
base  = chaikin(base, 2)          # 所有折角圆滑化

def shape(scale):
    return [(x*scale, y*scale) for x, y in base]

def layer(scale, color):
    m = Image.new("L", (S, S), 0)
    ImageDraw.Draw(m).polygon([P(x, y) for x, y in shape(scale)], fill=255)
    lay = Image.new("RGBA", (S, S), color); lay.putalpha(m)
    return lay

out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
out.alpha_composite(layer(1.000, (14, 46, 94, 255)))     # 描边

grad = Image.new("RGBA", (S, S)); gd = ImageDraw.Draw(grad)
top, bot = (46, 216, 255), (12, 158, 228)
for y in range(S):
    t = y/(S-1)
    gd.line([(0, y), (S, y)], fill=(int(top[0]+(bot[0]-top[0])*t),
                                    int(top[1]+(bot[1]-top[1])*t),
                                    int(top[2]+(bot[2]-top[2])*t), 255))
face = grad.copy(); face.putalpha(layer(0.905, (255,255,255,255)).split()[-1])
out.alpha_composite(face)

pi = Image.new("RGBA", (S, S), (0, 0, 0, 0)); pd = ImageDraw.Draw(pi)
white = (255, 255, 255, 255)
def rr(x0, y0, x1, y1, r):
    pd.rounded_rectangle([P(x0, y0), P(x1, y1)], radius=int(r*K), fill=white)
rr(-0.285, -0.360, 0.285, -0.200, 0.052)      # 顶横
rr(-0.242, -0.275, -0.095, 0.175, 0.052)      # 左竖
rr( 0.095, -0.275,  0.242, 0.175, 0.052)      # 右竖（与左竖对称）
out.alpha_composite(pi)

bb = out.split()[-1].getbbox(); out = out.crop(bb)
w2, h2 = out.size; side2 = max(w2, h2); pad = int(side2*0.005)
cv = Image.new("RGBA", (side2+2*pad, side2+2*pad), (0,0,0,0))
cv.alpha_composite(out, ((side2+2*pad-w2)//2, (side2+2*pad-h2)//2))
cv = cv.resize((1024,1024), Image.LANCZOS)
cv.save("icon.png")
cv.save("icon.ico", sizes=[(256,256),(128,128),(64,64),(48,48),(40,40),(32,32),(24,24),(20,20),(16,16)])
print("done")
