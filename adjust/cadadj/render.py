"""疊圖：單一狀態（調整前或調整後）依公差狀態上色，現況點依離線距離上色；整區索引圖。"""
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import Polygon

FONT = 'C:/Windows/Fonts/msjh.ttc'
FONTB = 'C:/Windows/Fonts/msjhbd.ttc'

# 宗地狀態色（RGBA 填色）
C_OK = (40, 200, 90)
C_SHORT = (235, 40, 40)
C_OVER = (255, 150, 0)
C_UNREG = (170, 170, 170)
C_EXCL = (90, 140, 255)
# 現況點色
P_GOOD = (60, 230, 90)      # ≤0.36 m
P_MID = (255, 220, 0)       # ≤1 m
P_BAD = (255, 40, 200)      # >1 m


def status_color(r, which):
    if r['excluded']:
        return C_EXCL
    if r['unreg']:
        return C_UNREG
    ok, short = r['ok' + which], r['short' + which]
    return C_OK if ok else (C_SHORT if short else C_OVER)


def pt_color(d):
    return P_GOOD if d <= 0.36 else (P_MID if d <= 1.0 else P_BAD)


def _font(sz, bold=False):
    return ImageFont.truetype(FONTB if bold else FONT, sz)


def render_state(ortho, M, P, rows, which, survey, dist, bbox, px_w=900, hi=(), title=None, labels=True, cand=None, near_keys=None):
    """which='0' 調整前（廠商）、'1' 調整後。dist：每個現況點到該狀態地籍線的距離。"""
    e0, n0, e1, n1 = bbox
    res = (e1 - e0) / px_w
    im, _ = ortho.crop(e0, n0, e1, n1, res)
    base = Image.fromarray(im).convert('RGB')
    base = Image.blend(base, Image.new('RGB', base.size, (0, 0, 0)), 0.2).convert('RGBA')
    fill = Image.new('RGBA', base.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(fill)
    kc = M.kc

    def px(p):
        return ((p[1] - e0) / res, (n1 - p[0]) / res)

    vis = [k for k in M.keys if any(e0 - 30 < P[i][1] < e1 + 30 and n0 - 30 < P[i][0] < n1 + 30 for i in kc.rings[k])]
    # 地中地先畫外圈再畫內圈
    vis.sort(key=lambda k: k in M.inside_of)
    for k in vis:
        c = status_color(rows[k], which)
        a = 140 if k in hi else 100
        fd.polygon([px(P[i]) for i in kc.rings[k]], fill=c + (a,))
    out = Image.alpha_composite(base, fill)
    dr = ImageDraw.Draw(out)
    line_c = (255, 255, 255) if which == '1' else (255, 255, 255)
    for k in vis:
        pts = [px(P[i]) for i in kc.rings[k]]
        dr.line(pts + [pts[0]], fill=line_c, width=1)
    for k in vis:
        if k in hi:
            pts = [px(P[i]) for i in kc.rings[k]]
            dr.line(pts + [pts[0]], fill=(0, 230, 255), width=4)
    rr = 4 if res < 0.6 else 2
    for j, ((y, x), d) in enumerate(zip(survey, dist)):
        if e0 < x < e1 and n0 < y < n1:
            c = px((y, x))
            if cand is not None and not cand[j]:
                dr.ellipse([c[0] - 2, c[1] - 2, c[0] + 2, c[1] + 2], fill=(200, 200, 200))
                continue
            dr.ellipse([c[0] - rr, c[1] - rr, c[0] + rr, c[1] + rr], fill=pt_color(d), outline=(0, 0, 0))
    if labels:
        f = _font(16, True); f2 = _font(15, True)
        near = set(near_keys or [])
        for k in vis:
            poly = Polygon([(P[i][1], P[i][0]) for i in kc.rings[k]])
            if not poly.is_valid:
                poly = poly.buffer(0)
            minpx = 120 if (k in near or k in hi) else 600
            if poly.is_empty or poly.area / res ** 2 < minpx:
                continue
            rp = poly.representative_point()
            if not (e0 < rp.x < e1 and n0 < rp.y < n1):
                continue
            c = px((rp.y, rp.x))
            r = rows[k]
            dr.text((c[0], c[1] - 9), r['label'], fill=(255, 255, 255), font=f, anchor='mm', stroke_width=3, stroke_fill=(0, 0, 0))
            if r['unreg'] or r['excluded']:
                t2, col = ('道路' if r.get('road') else '未登記' if r['unreg'] else '不比對'), (210, 210, 210)
            else:
                d = r['a' + which] - r['reg']
                t2 = f'{d:+.1f}㎡'
                col = status_color(r, which)
                col = tuple(min(255, int(v * 0.6 + 255 * 0.4)) for v in col)
                if r['ok' + which] and d < 0:
                    col = (255, 225, 60)    # 公差內但小於登記面積
            dr.text((c[0], c[1] + 10), t2, fill=col, font=f2, anchor='mm', stroke_width=3, stroke_fill=(0, 0, 0))
    if title:
        f = _font(26, True)
        bg = (150, 30, 30) if which == '0' else (20, 110, 60)
        w = dr.textlength(title, font=f)
        dr.rectangle([0, 0, w + 24, 40], fill=bg + (230,))
        dr.text((12, 20), title, fill=(255, 255, 255), font=f, anchor='lm')
    # 比例尺
    L = _nice((e1 - e0) / 5)
    x0, y0 = out.width - 20 - L / res, out.height - 22
    dr.rectangle([x0 - 6, y0 - 22, out.width - 12, out.height - 8], fill=(0, 0, 0, 160))
    dr.line([(x0, y0), (out.width - 20, y0)], fill=(255, 255, 255), width=4)
    dr.text(((x0 + out.width - 20) / 2, y0 - 12), f'{L:g} m', fill=(255, 255, 255), font=_font(14), anchor='mm')
    return out.convert('RGB')


def _nice(v):
    for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if s >= v * 0.6:
            return s
    return 1000


class IndexMap:
    """整區索引底圖（調整後狀態上色），每案再疊外框。"""

    def __init__(self, ortho, M, P, rows, px_w=420):
        kc = M.kc
        xs = [P[i][1] for k in M.keys for i in kc.rings[k]]
        ys = [P[i][0] for k in M.keys for i in kc.rings[k]]
        pad = 60
        e0, e1, n0, n1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
        self.res = (e1 - e0) / px_w
        self.e0, self.n1 = e0, n1
        im, _ = ortho.crop(e0, n0, e1, n1, self.res)
        base = Image.fromarray(im).convert('RGB')
        base = Image.blend(base, Image.new('RGB', base.size, (0, 0, 0)), 0.45).convert('RGBA')
        fill = Image.new('RGBA', base.size, (0, 0, 0, 0))
        fd = ImageDraw.Draw(fill)
        outline = Image.new('RGBA', base.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(outline)
        for k in M.keys:
            pts = [self.px(P[i]) for i in kc.rings[k]]
            fd.polygon(pts, fill=(255, 255, 255, 40))
            od.line(pts + [pts[0]], fill=(255, 255, 255, 120), width=1)
        self.base = Image.alpha_composite(Image.alpha_composite(base, fill), outline)

    def px(self, p):
        return ((p[1] - self.e0) / self.res, (self.n1 - p[0]) / self.res)

    def mark(self, bbox, tag):
        im = self.base.copy()
        dr = ImageDraw.Draw(im)
        e0, n0, e1, n1 = bbox
        a = self.px((n1, e0)); b = self.px((n0, e1))
        cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        r = max(8, (b[0] - a[0]) / 2)
        dr.rectangle([cx - r, cy - r, cx + r, cy + r], outline=(0, 230, 255), width=3)
        dr.line([(cx, 0), (cx, cy - r)], fill=(0, 230, 255, 160), width=1)
        dr.line([(0, cy), (cx - r, cy)], fill=(0, 230, 255, 160), width=1)
        dr.text((cx + r + 4, cy - r - 2), tag, fill=(0, 230, 255), font=_font(18, True), stroke_width=2, stroke_fill=(0, 0, 0))
        return im.convert('RGB')

    def mark_many(self, items):
        """items: [(bbox, tag, rgb)]，全區案件位置總圖。"""
        im = self.base.copy()
        dr = ImageDraw.Draw(im)
        f = _font(max(12, int(im.width / 70)), True)
        for bbox, tag, col in items:
            e0, n0, e1, n1 = bbox
            a = self.px((n1, e0)); b = self.px((n0, e1))
            cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            r = max(6, (b[0] - a[0]) / 2)
            dr.rectangle([cx - r, cy - r, cx + r, cy + r], outline=col, width=2)
            dr.text((cx, cy - r - 2), tag, fill=col, font=f, anchor='mb', stroke_width=2, stroke_fill=(0, 0, 0))
        return im.convert('RGB')
