"""現況證據：每種來源轉成「點＋權重＋類別」，給錨定投票與鎖點用。

權重（使用者 2026-12-10：越高價值權重越重）：
  建物框（電子地圖 EMAP）  3.0   房子位置最可靠，但不一定全對 → 仍需共識
  測點（大範圍連續）        2.0
  測點（零星）              1.0
  航照直線段（LSD）         0.3
"""
from __future__ import annotations
import numpy as np, cv2
from scipy.spatial import cKDTree

W_BLD, W_RUN, W_PT, W_IMG = 3.0, 2.0, 1.0, 0.3
KIND = {'bld': 0, 'run': 1, 'pt': 2, 'img': 3}


def building_edges(ortho_emap, bbox, res=0.25):
    """從 EMAP 圖磚取建物（淡紫色塊）輪廓，回傳線段 [(e0,n0,e1,n1)]。"""
    im, (E0, N1, r) = ortho_emap.crop(*bbox, res)
    f = im.astype(np.int32)
    R, G, B = f[..., 0], f[..., 1], f[..., 2]
    m = ((B - G >= 4) & (R - G >= 4) & (B > 200) & (B < 245) & (G < 233)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    segs = []; polys = []
    for c in cnts:
        if cv2.contourArea(c) * r * r < 20:
            continue
        ap = cv2.approxPolyDP(c, 0.6 / r, True)[:, 0, :]
        polys.append(np.c_[E0 + (ap[:, 0] + .5) * r, N1 - (ap[:, 1] + .5) * r])
        for i in range(len(ap)):
            (c0, r0), (c1, r1) = ap[i], ap[(i + 1) % len(ap)]
            e0, n0 = E0 + (c0 + .5) * r, N1 - (r0 + .5) * r
            e1, n1 = E0 + (c1 + .5) * r, N1 - (r1 + .5) * r
            if np.hypot(e1 - e0, n1 - n0) >= 3:
                segs.append((e0, n0, e1, n1))
    return (np.array(segs) if segs else np.zeros((0, 4))), polys


def seg_points(segs, step=1.0):
    out = []
    for e0, n0, e1, n1 in segs:
        L = np.hypot(e1 - e0, n1 - n0); n = max(1, int(L / step)); t = (np.arange(n) + .5) / n
        out.append(np.c_[e0 + (e1 - e0) * t, n0 + (n1 - n0) * t])
    return np.vstack(out) if out else np.zeros((0, 2))


def evidence(survey_xy, bld_segs, img_segs):
    """回傳 xy (n,2)、w (n,)、kind (n,)。"""
    S = np.asarray(survey_xy)
    tr = cKDTree(S)
    run = np.array([len(c) >= 5 for c in tr.query_ball_point(S, 20)])
    Bp = seg_points(bld_segs); Ip = seg_points(img_segs)
    xy = np.vstack([Bp, S, Ip])
    w = np.r_[np.full(len(Bp), W_BLD), np.where(run, W_RUN, W_PT), np.full(len(Ip), W_IMG)]
    kind = np.r_[np.full(len(Bp), KIND['bld']), np.where(run, KIND['run'], KIND['pt']), np.full(len(Ip), KIND['img'])]
    return xy, w, kind
