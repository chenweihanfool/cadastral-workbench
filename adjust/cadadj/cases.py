"""調整結果分案：把宗地與現況點依問題型態分群，供 HTML 報告逐案呈現。"""
from __future__ import annotations
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from .model import is_unregistered
from .kcio import label


def adjacency(M):
    nb = {k: set() for k in M.keys}
    for e, ps in M.edges().items():
        for a in ps:
            for b in ps:
                if a != b:
                    nb[a].add(b)
    for h, o in M.inside_of.items():
        nb[h].add(o); nb[o].add(h)
    return nb


def components(keys, nb):
    keys = list(keys); s = set(keys); seen = set(); out = []
    for k in keys:
        if k in seen:
            continue
        stack = [k]; comp = []
        seen.add(k)
        while stack:
            u = stack.pop(); comp.append(u)
            for v in nb[u]:
                if v in s and v not in seen:
                    seen.add(v); stack.append(v)
        out.append(comp)
    return out


def bbox_of(M, P, keys, pad=25, min_half=60):
    xs = [P[i][1] for k in keys for i in M.kc.rings[k]]
    ys = [P[i][0] for k in keys for i in M.kc.rings[k]]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    h = max((max(xs) - min(xs)) / 2 + pad, (max(ys) - min(ys)) / 2 + pad, min_half)
    return (cx - h, cy - h, cx + h, cy + h)


def point_clusters(XY, link=15.0):
    if len(XY) == 0:
        return []
    tr = cKDTree(XY)
    pairs = tr.query_pairs(link, output_type='ndarray')
    n = len(XY)
    g = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)) if len(pairs) else coo_matrix((n, n))
    nc, lab = connected_components(g, directed=False)
    return [np.where(lab == c)[0] for c in range(nc)]


def build(M, P0, P1, survey_yx, match, d_before, d_after, reverted=()):
    """回傳 dict：每宗狀態 rows、各類案件 lists。"""
    nb = adjacency(M)
    rows = {}
    for k in M.keys:
        s0 = M.status(k, P0); s1 = M.status(k, P1)
        disp = max(np.hypot(P1[i][0] - P0[i][0], P1[i][1] - P0[i][1]) for i in M.kc.rings[k])
        rows[k] = dict(key=k, label=label(k), reg=s0['reg'], a0=s0['area'], a1=s1['area'], tol=s0['tol'],
                       r0=s0['ratio'], r1=s1['ratio'], ok0=s0['ok'], ok1=s1['ok'], short0=s0['short'], short1=s1['short'],
                       unreg=is_unregistered(k, M.reg[k]), disp=disp, excluded=k in M.exclude)
    # 宗地邊界附近的現況點數（調整前圖）
    from shapely.geometry import Polygon
    from shapely.strtree import STRtree
    S_xy = np.array([[x, y] for y, x in survey_yx])
    tr = cKDTree(S_xy)
    for k in M.keys:
        poly = Polygon([(P0[i][1], P0[i][0]) for i in M.kc.rings[k]])
        b = poly.bounds
        cand = tr.query_ball_point(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), np.hypot(b[2] - b[0], b[3] - b[1]) / 2 + 3)
        ring = poly.exterior
        n = 0
        for i in cand:
            from shapely.geometry import Point
            if ring.distance(Point(S_xy[i])) <= 3.0:
                n += 1
        rows[k]['npts'] = n
    # 影像假點：數到各宗邊上的假點
    img_on = {}
    if match is not None:
        ek = list(M.edges().values())
        for e, kind in zip(match['pedge'], match['kind']):
            if kind == 1 and e >= 0:
                for k in ek[e]:
                    img_on[k] = img_on.get(k, 0) + 1
    for k in M.keys:
        rows[k]['nimg'] = img_on.get(k, 0)

    cases = {}
    # A 面積救回
    A = [k for k, r in rows.items() if r['ok0'] is False and r['short0'] and r['ok1'] and not r['short1']]
    A2 = [k for k, r in rows.items() if r['ok0'] is False and r['short0'] and (not r['ok1'] or r['short1'])]
    cases['area_fixed'] = sorted(components(A, nb), key=lambda c: -sum(rows[k]['r0'] for k in c))
    cases['area_partial'] = A2
    # B 推圖偏移：大範圍現況點群，調整前離線遠、調整後貼合
    run = match['run'] if match is not None else np.zeros(len(survey_yx), bool)
    idx = np.where(run)[0]
    B, C1 = [], []
    for cl in point_clusters(S_xy[idx]):
        pts = idx[cl]
        if len(pts) < 5:
            continue
        m0 = float(np.median(d_before[pts])); m1 = float(np.median(d_after[pts]))
        item = dict(pts=pts, before=m0, after=m1, n=len(pts))
        if m0 > 0.8 and m0 - m1 > 0.4:
            B.append(item)
        if m1 > 0.6:
            C1.append(item)
    cases['shift'] = sorted(B, key=lambda t: -(t['before'] - t['after']) * t['n'])
    cases['conflict_area_won'] = sorted(C1, key=lambda t: -t['after'] * t['n'])
    # C2 現況優先：調整後仍超公差、但邊上有大範圍現況點且貼合
    C2 = [k for k, r in rows.items() if r['ok1'] is False and r['npts'] >= 5]
    cases['conflict_survey_won'] = sorted(C2, key=lambda k: -rows[k]['r1'])
    # D 測點不足
    D = [k for k, r in rows.items() if r['ok0'] is False and r['npts'] == 0]
    cases['no_survey'] = sorted(D, key=lambda k: -rows[k]['r0'])
    # E 犧牲未登記地
    E = [k for k, r in rows.items() if r['unreg'] and abs(r['a1'] - r['a0']) > max(20, 0.03 * r['a0'])]
    cases['unreg_buffer'] = sorted(E, key=lambda k: rows[k]['a1'] - rows[k]['a0'])
    # F 仍超公差
    cases['still_out'] = sorted([k for k, r in rows.items() if r['ok1'] is False], key=lambda k: -rows[k]['r1'])
    cases['reverted'] = list(reverted)
    return rows, cases, nb
