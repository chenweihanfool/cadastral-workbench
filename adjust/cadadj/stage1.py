"""第一階段：分區錨定撐開 → 初始位移與鎖定點（含現況分量）。"""
from __future__ import annotations
import os, pickle, time
import numpy as np
from scipy.spatial import cKDTree
from .zones import make_zones
from .sweep import run_zones, _seg_dist
from .features import building_edges, evidence, KIND
from .ortho import Ortho
from . import cases as C


def lock_kinds(M, P1, locked, ev_xy, ev_kind, strips, tol=0.5):
    """每個鎖定點的現況分量：房子 > 成片測點 > 零星測點；只靠道路邊者降為 road。"""
    eparc = {}
    for k in M.keys:
        r = M.kc.rings[k]
        for i in range(len(r)):
            a, b = r[i], r[(i + 1) % len(r)]
            eparc.setdefault((min(a, b), max(a, b)), set()).add(k)
    inc = {}
    for (a, b), ks in eparc.items():
        road = bool(ks & strips)          # 這條邊的一側是道路／水路帶狀地
        inc.setdefault(a, []).append((a, b, road)); inc.setdefault(b, []).append((a, b, road))
    tree = cKDTree(ev_xy)
    xy = lambda p: np.array([P1[p][1], P1[p][0]])
    out = {}
    for pid in locked:
        best = None; road_only = True
        for a, b, road in inc.get(pid, []):
            A, B = xy(a), xy(b)
            idx = tree.query_ball_point((A + B) / 2, np.linalg.norm(B - A) / 2 + tol)
            if not idx:
                continue
            idx = np.array(idx)
            d = np.array([_seg_dist(q, A, B) for q in ev_xy[idx]])
            ks = set(ev_kind[idx[d <= tol]].tolist())
            if not ks:
                continue
            if not road:
                road_only = False
            for name in ('bld', 'run', 'pt', 'img'):
                if KIND[name] in ks:
                    if best is None or ['bld', 'run', 'pt', 'img'].index(name) < ['bld', 'run', 'pt', 'img'].index(best):
                        best = name
                    break
        if best is None:
            best = 'img'
        if best != 'bld' and road_only:
            best = 'road'
        out[pid] = best
    return out


def run(SEC, M, kc, survey_xy, img, cache='cache', log=print):
    t0 = time.time()
    nb = C.adjacency(M)
    Z, strips = make_zones(M, kc.points, nb)
    XY = np.array([[p[1], p[0]] for p in kc.points.values()])
    bb = (*(XY.min(0) - 20), *(XY.max(0) + 20))
    bp_path = f'{cache}/{SEC}_bld.pkl'
    if os.path.exists(bp_path):
        bs, bp = pickle.load(open(bp_path, 'rb'))
    else:
        bs, bp = building_edges(Ortho(cache, layer='EMAP'), bb)
        pickle.dump((bs, bp), open(bp_path, 'wb'))
    ev = evidence(survey_xy, bs, img)
    ref, locked, diag = run_zones(M, Z, kc.points, *ev, bp)
    # 未落在任何分區的點（帶狀地另一側等）：取附近有位移點的反距離加權
    have = np.array(list(ref.keys())); V = np.array([ref[p] for p in have])
    H = np.array([[kc.points[p][1], kc.points[p][0]] for p in have])
    tr = cKDTree(H)
    init = dict(ref)
    for pid, p in kc.points.items():
        if pid in init:
            continue
        d, j = tr.query([p[1], p[0]], k=min(8, len(H)))
        w = 1 / np.maximum(d, 1) ** 2
        init[pid] = (V[j] * w[:, None]).sum(0) / w.sum()
    P1 = {pid: [p[0] + init[pid][1], p[1] + init[pid][0]] for pid, p in kc.points.items()}
    kinds = lock_kinds(M, P1, locked, ev[0], ev[2], strips)
    locks = {pid: (locked[pid], kinds[pid]) for pid in locked}
    log(f'第一階段 {len(Z)} 區、鎖定 {len(locks)} 點 {dict(zip(*np.unique(list(kinds.values()), return_counts=True)))}，{time.time()-t0:.0f} 秒')
    return dict(init=init, locks=locks, diag=diag, zones=Z, strips=strips, bld=bp, ev=ev)
