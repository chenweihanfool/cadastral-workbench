"""自動分區：以細長帶狀地（道路、水路）為界把宗地切成區塊，過大的區塊再依位置切小。"""
from __future__ import annotations
import numpy as np
from shapely.geometry import Polygon


def strip_parcels(M, P, max_width=10.0, max_width_reg=6.0, min_len=40.0):
    """平均寬度（面積／半周長）小、長度夠的宗地視為帶狀地（道路、水路）。登記地門檻較嚴。"""
    out = set()
    for k in M.keys:
        reg = M.reg.get(k) and k[0] < 9000
        mw = max_width_reg if reg else max_width
        poly = Polygon([(P[i][1], P[i][0]) for i in M.kc.rings[k]])
        if not poly.is_valid:
            poly = poly.buffer(0)
        A = poly.area; L = poly.length / 2
        if L > 0 and A / L < mw and L > min_len:
            out.add(k)
    return out


def make_zones(M, P, nb, max_size=320.0):
    strips = strip_parcels(M, P)
    rest = [k for k in M.keys if k not in strips]
    s = set(rest); seen = set(); comps = []
    for k in rest:
        if k in seen:
            continue
        st = [k]; seen.add(k); comp = []
        while st:
            u = st.pop(); comp.append(u)
            for v in nb[u]:
                if v in s and v not in seen:
                    seen.add(v); st.append(v)
        comps.append(comp)
    cen = {k: np.mean([[P[i][1], P[i][0]] for i in M.kc.rings[k]], axis=0) for k in M.keys}
    zones = []
    for comp in comps:
        C = np.array([cen[k] for k in comp])
        span = np.ptp(C, axis=0).max() if len(C) > 1 else 0
        if span <= max_size:
            zones.append(comp); continue
        n = int(np.ceil((np.ptp(C[:, 0]) / max_size))) * int(np.ceil((np.ptp(C[:, 1]) / max_size)))
        n = max(2, n)
        # 簡易 k-means
        rng = np.random.default_rng(0)
        mu = C[rng.choice(len(C), n, replace=False)]
        for _ in range(30):
            lab = np.argmin(((C[:, None, :] - mu[None]) ** 2).sum(-1), 1)
            mu = np.array([C[lab == j].mean(0) if (lab == j).any() else mu[j] for j in range(n)])
        for j in range(n):
            g = [comp[i] for i in np.where(lab == j)[0]]
            if g:
                zones.append(g)
    return zones, strips
