"""判斷「道路內宗地」：不管面積，只維持原圖線形與路寬（使用者 2026-12-10）。

1. 形狀像道路（平均寬 ≤12 m、長寬比 ≥3），且 ≥50% 落在電子地圖（EMAP）道路面 ±4 m 內。
2. 未登記的帶狀地（電子地圖沒畫的土路、水路）。
3. 夾在道路宗地之間的小碎地（≤200 ㎡、寬 ≤12 m、與 ≥2 宗道路相鄰）。
面積檔代碼欄分不出道路（道路與農地同為 J 7），航照路面在林區太雜，都不採用。
"""
from __future__ import annotations
import numpy as np, cv2
from shapely.geometry import Polygon
from .model import is_unregistered


def emap_road_mask(ortho_emap, bbox, res=0.5):
    im, _ = ortho_emap.crop(*bbox, res)
    f = im.astype(int); R, G, B = f[..., 0], f[..., 1], f[..., 2]
    road = ((R >= 252) & (G >= 252) & (B >= 252)) | ((R > 235) & (G > 200) & (B < 190))
    return cv2.dilate(road.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))) > 0


def road_parcels(M, P, nb, strips, road_dil, bbox, res=0.5):
    kc = M.kc; why = {}
    geo = {}
    for k in M.keys:
        r = kc.rings[k]
        pg = Polygon([(P[i][1], P[i][0]) for i in r]).buffer(0)
        A = pg.area; L = pg.length / 2; W = A / L if L else 0
        poly = np.array([[(P[i][1] - bbox[0]) / res, (bbox[3] - P[i][0]) / res] for i in r], np.int32)
        m = np.zeros(road_dil.shape, np.uint8); cv2.fillPoly(m, [poly], 1)
        c = road_dil[m > 0].mean() if m.any() else 0
        geo[k] = (A, W, L / W if W else 0, c)
        if W <= 12 and L / max(W, 1e-9) >= 3 and c >= 0.5:
            why[k] = f'形狀像道路（寬 {W:.1f} m）且落在電子地圖道路面'
        elif k in strips and is_unregistered(k, M.reg[k]):
            why[k] = '未登記帶狀地（土路／水路）'
    for _ in range(2):
        for k, (A, W, ra, c) in geo.items():
            if k not in why and A <= 200 and W <= 12 and sum(1 for j in nb[k] if j in why) >= 2:
                why[k] = '夾在道路宗地之間的小碎地'
    return why
