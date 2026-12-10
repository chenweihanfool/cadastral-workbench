"""宗地模型：面積、公差、地中地、鄰接邊。"""
from __future__ import annotations
import math
import numpy as np
from shapely.geometry import Polygon, Point
from shapely.strtree import STRtree


def tol_1200(F):
    """地籍測量實施規則第 243 條，比例尺 1/1200：(0.25＋0.07×⁴√F)×√F。"""
    F = max(F, 0.0)
    return (0.25 + 0.07 * F ** 0.25) * math.sqrt(F)


def ring_area(ids, P):
    """有號面積（以第一點為原點避免大數相減）。P: id -> (y, x)。逆時針（x 東、y 北）為正。"""
    if len(ids) < 3:
        return 0.0
    oy, ox = P[ids[0]]
    s = 0.0
    n = len(ids)
    for i in range(n):
        y1, x1 = P[ids[i]]; y2, x2 = P[ids[(i + 1) % n]]
        s += (x1 - ox) * (y2 - oy) - (x2 - ox) * (y1 - oy)
    return s / 2


def is_unregistered(key, reg):
    """9XXX 未登記地（母號 ≥ 9000）或沒有登記面積者。"""
    return key[0] >= 9000 or not reg


class Parcels:
    def __init__(self, kc, reg_override=None, exclude=None):
        self.kc = kc
        self.P = kc.points
        self.keys = [k for k, r in kc.rings.items() if len(r) >= 3 and all(i in self.P for i in r)]
        self.reg = {k: (kc.par.get(k, {}).get('reg') or 0.0) for k in self.keys}
        if reg_override:
            self.reg.update(reg_override)
        self.exclude = set(exclude or [])     # 不設面積目標者（異動未更新等）
        self.sign = {k: (1 if ring_area(kc.rings[k], self.P) >= 0 else -1) for k in self.keys}
        self._find_holes()

    def poly(self, k, P=None):
        P = P or self.P
        return Polygon([(P[i][1], P[i][0]) for i in self.kc.rings[k]])

    def _find_holes(self):
        """地中地：內圈宗地完全落在外圈宗地內。以代表點判斷。"""
        polys = [self.poly(k).buffer(0) for k in self.keys]
        tree = STRtree(polys)
        self.holes = {k: [] for k in self.keys}
        self.inside_of = {}
        for j, k in enumerate(self.keys):
            pj = polys[j]
            if pj.is_empty:
                continue
            rp = pj.representative_point()
            cands = tree.query(rp)
            best = None
            for i in cands:
                if i == j:
                    continue
                pi = polys[i]
                if pi.area > pj.area and pi.contains(pj.buffer(-0.01)) and not pj.contains(pi):
                    if best is None or polys[best].area > pi.area:
                        best = i
            if best is not None:
                self.holes[self.keys[best]].append(k)
                self.inside_of[k] = self.keys[best]

    def area(self, k, P=None):
        P = P or self.P
        a = abs(ring_area(self.kc.rings[k], P))
        for h in self.holes.get(k, []):
            a -= abs(ring_area(self.kc.rings[h], P))
        return a

    def status(self, k, P=None):
        a = float(self.area(k, P))
        R = self.reg[k]
        if is_unregistered(k, R) or k in self.exclude:
            return dict(area=a, reg=R, diff=None, tol=None, ratio=None, ok=None, short=None)
        T = tol_1200(R)
        d = a - R
        return dict(area=a, reg=R, diff=d, tol=T, ratio=abs(d) / T if T else None,
                    ok=bool(abs(d) <= T), short=bool(d < 0))

    def edges(self):
        """邊 -> 使用該邊的宗地。"""
        E = {}
        for k in self.keys:
            r = self.kc.rings[k]
            for i in range(len(r)):
                a, b = r[i], r[(i + 1) % len(r)]
                if a == b:
                    continue
                e = (a, b) if a < b else (b, a)
                E.setdefault(e, []).append(k)
        return E
