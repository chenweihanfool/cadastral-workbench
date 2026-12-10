"""調整前後的評估指標。"""
import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree


def area_stats(M, P=None):
    n = ok = short = shortout = 0
    for k in M.keys:
        s = M.status(k, P)
        if s['ok'] is None:
            continue
        n += 1; ok += s['ok']; short += s['short']; shortout += (s['short'] and not s['ok'])
    return dict(n=n, ok=ok, ok_pct=ok / n * 100, short=short, short_out=shortout)


def survey_fit(M, survey_yx, P=None, near=5.0):
    P = P or M.P
    segs = []
    for (a, b), ps in M.edges().items():
        segs.append(LineString([(P[a][1], P[a][0]), (P[b][1], P[b][0])]))
    tree = STRtree(segs)
    d = []
    for y, x in survey_yx:
        pt = Point(x, y)
        i = tree.nearest(pt)
        d.append(segs[i].distance(pt))
    d = np.array(d)
    m = d <= near
    return dict(n=int(m.sum()), le36=float((d[m] <= 0.36).mean() * 100), median=float(np.median(d[m])), d=d)


def validity(M, P):
    bad = []
    for k in M.keys:
        p = Polygon([(P[i][1], P[i][0]) for i in M.kc.rings[k]])
        if not p.is_valid:
            p0 = Polygon([(M.P[i][1], M.P[i][0]) for i in M.kc.rings[k]])
            if p0.is_valid:
                bad.append(k)
    return bad


def overlaps(M, P, min_area=0.5):
    """宗地兩兩重疊（扣除地中地關係），回傳 {(k1,k2): 面積}。"""
    keys = M.keys
    polys = [Polygon([(P[i][1], P[i][0]) for i in M.kc.rings[k]]).buffer(0) for k in keys]
    tree = STRtree(polys)
    out = {}
    for i, p in enumerate(polys):
        for j in tree.query(p):
            if j <= i:
                continue
            a, b = keys[i], keys[j]
            if M.inside_of.get(a) == b or M.inside_of.get(b) == a:
                continue
            ar = p.intersection(polys[j]).area
            if ar >= min_area:
                out[(a, b)] = ar
    return out
